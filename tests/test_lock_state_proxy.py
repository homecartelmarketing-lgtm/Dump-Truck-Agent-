import asyncio
import json
import os
import time
from pathlib import Path

import pytest


def test_cdp_lock_mutual_exclusion_and_release(tmp_path: Path):
    import dumptruck_lock

    lock_file = tmp_path / "facebook_9227.lock"
    with dumptruck_lock.cdp_lock("discover", lock_file=lock_file) as acquired:
        assert acquired is True
        owner = dumptruck_lock.current_lock_owner(lock_file=lock_file)
        assert owner is not None
        assert owner["job"] == "discover"
        assert owner["pid"] == os.getpid()

        # Second lock while live process holds it must fail immediately when wait_seconds=0
        with dumptruck_lock.cdp_lock("watch", wait_seconds=0, lock_file=lock_file) as second:
            assert second is False

    assert not lock_file.exists()
    assert dumptruck_lock.current_lock_owner(lock_file=lock_file) is None


def test_cdp_lock_reclaims_dead_pid_and_corrupt_lock(tmp_path: Path):
    import dumptruck_lock

    lock_file = tmp_path / "facebook_9227.lock"
    # Dead PID lock
    lock_file.write_text(json.dumps({"job": "old", "pid": 999999, "started_at": time.time()}), encoding="utf-8")
    with dumptruck_lock.cdp_lock("harvest", lock_file=lock_file) as acquired:
        assert acquired is True

    # Corrupt lock JSON
    lock_file.write_text("{corrupt-json", encoding="utf-8")
    with dumptruck_lock.cdp_lock("engage", lock_file=lock_file) as acquired:
        assert acquired is True


def test_state_corrupt_recovery_and_atomic_save(tmp_path: Path):
    import dumptruck_state

    st_path = tmp_path / "dumptruck_state.json"
    st_path.write_text("{truncated", encoding="utf-8")

    st = dumptruck_state.load_state(st_path)
    assert isinstance(st, dict)
    assert "claimed_posts" in st
    assert "needs_human" in st
    assert st_path.with_suffix(".json.corrupt").exists()

    st["keyword_index"] = 3
    dumptruck_state.save_state(st, st_path)
    reloaded = dumptruck_state.load_state(st_path)
    assert reloaded["keyword_index"] == 3


def test_state_cooldown_and_checkpoint_lock_protection(tmp_path: Path):
    import dumptruck_state

    st = dumptruck_state.load_state(tmp_path / "state.json")
    dumptruck_state.set_cooldown(st, minutes=60, reason="facebook_login_required")
    active, msg = dumptruck_state.is_cooldown_active(st)
    assert active is True
    assert "facebook_login_required" in msg

    ok, _ = dumptruck_state.clear_cooldown_safe(st, force=False)
    assert ok is True
    assert dumptruck_state.is_cooldown_active(st)[0] is False

    # Checkpoint lock requires force=True
    dumptruck_state.set_cooldown(st, minutes=1440, reason="facebook_checkpoint")
    ok2, msg2 = dumptruck_state.clear_cooldown_safe(st, force=False)
    assert ok2 is False
    assert "facebook_checkpoint" in msg2
    assert dumptruck_state.is_cooldown_active(st)[0] is True

    ok3, _ = dumptruck_state.clear_cooldown_safe(st, force=True)
    assert ok3 is True
    assert dumptruck_state.is_cooldown_active(st)[0] is False


def test_state_claim_post_and_daily_caps(tmp_path: Path):
    import dumptruck_state

    st = dumptruck_state.load_state(tmp_path / "state.json")
    assert dumptruck_state.is_post_claimed(st, "post-123", "comment") is False
    assert dumptruck_state.claim_post_engagement(st, "post-123", "comment") is True
    assert dumptruck_state.is_post_claimed(st, "post-123", "comment") is True
    # Duplicate claim returns False
    assert dumptruck_state.claim_post_engagement(st, "post-123", "comment") is False
    # Different channel (dm) can still be claimed independently
    assert dumptruck_state.claim_post_engagement(st, "post-123", "dm") is True

    assert dumptruck_state.daily_engage_count(st, "2026-12-14") == 0
    assert dumptruck_state.record_engage_sent(st, "2026-12-14") == 1
    assert dumptruck_state.daily_engage_count(st, "2026-12-14") == 1

    assert dumptruck_state.daily_reply_count(st, "998877", "2026-12-14") == 0
    assert dumptruck_state.record_reply_sent(st, "998877", "2026-12-14") == 1
    assert dumptruck_state.daily_reply_count(st, "998877", "2026-12-14") == 1


def test_proxy_url_parsing_and_flags():
    import dumptruck_proxy

    cfg = dumptruck_proxy.parse_proxy_url("user1:pass%40word@proxy.example.com:8080")
    assert cfg is not None
    assert cfg.scheme == "http"
    assert cfg.host == "proxy.example.com"
    assert cfg.port == 8080
    assert cfg.username == "user1"
    assert cfg.password == "pass@word"
    assert "***@proxy.example.com:8080" in cfg.masked_display()
    assert cfg.auth_header_value().startswith("Basic ")

    assert dumptruck_proxy.build_chrome_proxy_flags(None) == []
    flags = dumptruck_proxy.build_chrome_proxy_flags("http://127.0.0.1:9228")
    assert "--proxy-server=http://127.0.0.1:9228" in flags


def test_proxy_bridge_starts_and_forwards_http():
    import dumptruck_proxy

    async def _run():
        received = {}

        async def mock_upstream(reader, writer):
            head = await reader.readuntil(b"\r\n\r\n")
            received["head"] = head.decode("latin-1")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK")
            await writer.drain()
            writer.close()

        upstream = await asyncio.start_server(mock_upstream, "127.0.0.1", 0)
        up_port = upstream.sockets[0].getsockname()[1]

        cfg = dumptruck_proxy.ProxyConfig(scheme="http", host="127.0.0.1", port=up_port, username="u", password="p")
        bridge = await dumptruck_proxy.start_bridge_server(cfg, host="127.0.0.1", port=0)
        br_port = bridge.sockets[0].getsockname()[1]

        try:
            r, w = await asyncio.open_connection("127.0.0.1", br_port)
            w.write(b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n\r\n")
            await w.drain()
            resp = await r.read()
            w.close()
            assert b"200 OK" in resp
            assert "Proxy-Authorization: Basic" in received["head"]
        finally:
            bridge.close()
            await bridge.wait_closed()
            upstream.close()
            await upstream.wait_closed()

    asyncio.run(_run())
