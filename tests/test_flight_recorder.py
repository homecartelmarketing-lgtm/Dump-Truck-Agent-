"""Tests for built-in Auto-Screenshot Flight Recorder and Dashboard debug-shots serving."""
from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import dumptruck_agent
import dumptruck_ui


_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)


def test_flight_recorder_captures_png_jsonl_and_prunes(tmp_path: Path) -> None:
    class FakeCDP:
        async def eval(self, js: str) -> Any:
            return "https://www.facebook.com/ando.dee.p.ramos/"

        async def capture_screenshot(self, out_path: Path) -> bool:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(_TINY_PNG)
            return True

    cdp = FakeCDP()
    # Record 3 snapshots with max_shots=2 -> must prune oldest PNG cleanly!
    entries = []
    for i in range(3):
        e = asyncio.run(
            dumptruck_agent.record_debug_snapshot(
                cdp,  # type: ignore[arg-type]
                base_dir=tmp_path,
                tag="recipient_mismatch",
                operator=f"Op_{i}",
                reason="wrong_header",
                max_shots=2,
            )
        )
        entries.append(e)
        time.sleep(0.05)

    shots_dir = tmp_path / "data" / "debug_shots"
    pngs = list(shots_dir.glob("*.png"))
    assert len(pngs) == 2
    assert all(p.read_bytes().startswith(b"\x89PNG") for p in pngs)

    jsonl = (shots_dir / "flight_recorder.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(jsonl) == 3
    parsed = json.loads(jsonl[-1])
    assert parsed["tag"] == "recipient_mismatch"
    assert parsed["operator"] == "Op_2"
    assert parsed["url"] == "https://www.facebook.com/ando.dee.p.ramos/"


def test_dashboard_exposes_debug_shots_and_blocks_traversal(tmp_path: Path) -> None:
    dumptruck_agent.save_groups_csv(tmp_path / "facebook_groups.csv", [])
    dumptruck_agent.save_leads_csv(tmp_path / "dumptruck_shortlist.csv", [])
    shots_dir = tmp_path / "data" / "debug_shots"
    shots_dir.mkdir(parents=True, exist_ok=True)
    (shots_dir / "shot1.png").write_bytes(_TINY_PNG)
    (shots_dir / "flight_recorder.jsonl").write_text(
        json.dumps({"at": "2026-12-16T10:00:00", "tag": "recipient_mismatch", "operator": "Ando", "screenshot": "shot1.png"}) + "\n",
        encoding="utf-8",
    )

    ui_dir = tmp_path / "ui"
    ui_dir.mkdir(parents=True, exist_ok=True)
    (ui_dir / "index.html").write_text("<html></html>", encoding="utf-8")

    server = dumptruck_ui.create_server(host="127.0.0.1", port=0, base_dir=tmp_path, ui_dir=ui_dir)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as resp:
            st = json.loads(resp.read().decode("utf-8"))
        assert len(st["debug_shots"]) == 1
        assert st["debug_shots"][0]["screenshot"] == "shot1.png"

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/debug-shots/shot1.png", timeout=5) as resp:
            assert resp.status == 200
            assert resp.read().startswith(b"\x89PNG")

        # Non-PNG or traversal attempt rejected cleanly
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/debug-shots/..%2Fdumptruck_state.json", timeout=5)
            assert False, "Expected HTTPError"
        except urllib.error.HTTPError as exc:
            assert exc.code in (400, 404)
    finally:
        server.shutdown()
        server.server_close()
