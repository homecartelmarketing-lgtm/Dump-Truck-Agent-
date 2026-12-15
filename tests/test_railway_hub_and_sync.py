"""End-to-end tests for Railway Control Tower (hub_db + hub_server + dumptruck_hub_client + worker integration)."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

import dumptruck_app
import dumptruck_hub_client
import dumptruck_jobs
import hub_db
import hub_server


@pytest.fixture()
def live_hub(tmp_path: Path):
    db = hub_db.HubDB(database_url="", sqlite_path=tmp_path / "hub.db")
    srv = hub_server.create_hub_server(
        host="127.0.0.1",
        port=0,
        db=db,
        api_token="worker-secret-123",
        admin_password="admin-password-456",
    )
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield {
        "url": f"http://127.0.0.1:{port}",
        "api_token": "worker-secret-123",
        "admin_password": "admin-password-456",
        "db": db,
        "server": srv,
    }
    srv.shutdown()
    srv.server_close()


def _http_json(
    url: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    hdrs = dict(headers or {})
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {}), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {"raw": raw}
        return exc.code, parsed, dict(exc.headers.items())


def _write_worker_env(work_dir: Path, hub_url: str, token: str, worker_name: str) -> None:
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / ".env").write_text(
        f"DUMPTRUCK_HUB_URL={hub_url}\n"
        f"DUMPTRUCK_HUB_TOKEN={token}\n"
        f"DUMPTRUCK_WORKER_NAME={worker_name}\n",
        encoding="utf-8",
    )


def test_health_and_auth_guards(live_hub: dict[str, Any]) -> None:
    base = live_hub["url"]
    code, body, _ = _http_json(f"{base}/health")
    assert code == 200
    assert body["ok"] is True
    assert body["db"] == "sqlite"

    # Unauthenticated worker sync rejected
    code, _, _ = _http_json(f"{base}/api/sync/heartbeat", method="POST", payload={"worker_name": "PC-1"})
    assert code == 401

    # Unauthenticated dashboard rejected
    code, _, _ = _http_json(f"{base}/api/dashboard")
    assert code == 401

    # Wrong admin password rejected
    code, _, _ = _http_json(f"{base}/api/auth/login", method="POST", payload={"password": "wrong"})
    assert code == 401

    # Valid admin login sets cookie and unlocks /api/dashboard
    code, body, hdrs = _http_json(
        f"{base}/api/auth/login",
        method="POST",
        payload={"password": live_hub["admin_password"]},
    )
    assert code == 200 and body["ok"] is True
    cookie = hdrs.get("Set-Cookie", "").split(";")[0]
    assert "dt_hub_session=" in cookie

    code, dash, _ = _http_json(f"{base}/api/dashboard", headers={"Cookie": cookie})
    assert code == 200
    assert dash["ok"] is True
    assert dash["db_backend"] == "sqlite"


def test_multi_pc_sync_dedupe_and_global_claim_lock(live_hub: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("DUMPTRUCK_HUB_URL", "DUMPTRUCK_HUB_TOKEN", "DUMPTRUCK_WORKER_NAME"):
        monkeypatch.delenv(k, raising=False)

    pc1 = tmp_path / "pc1"
    pc2 = tmp_path / "pc2"
    _write_worker_env(pc1, live_hub["url"], live_hub["api_token"], "PC-1-Office")
    _write_worker_env(pc2, live_hub["url"], live_hub["api_token"], "PC-2-Home")

    lead_from_pc1 = {
        "Operator_Name": "RAA Hauling Corp",
        "Group_Name": "Dump Truck Rental PH",
        "Group_URL": "https://www.facebook.com/groups/111111/",
        "Post_URL": "https://www.facebook.com/groups/111111/posts/999001/",
        "Author_Profile_URL": "https://www.facebook.com/raahauling.ph",
        "Truck_Capacity_CBM": "20 CBM",
        "Truck_Type": "10W Dump Truck",
        "Location": "Bulacan",
        "Rate_PHP_Per_Day": "14000",
        "Phone_Number": "0917-555-8899",
        "Outreach_Status": "Pending",
    }

    res = dumptruck_hub_client.push_leads([lead_from_pc1], base_dir=pc1)
    assert res and res["ok"] is True and res["inserted"] == 1

    # PC-1 claims lead before messaging -> ALLOWED
    allowed1, _ = dumptruck_hub_client.claim_lead(lead_from_pc1, base_dir=pc1)
    assert allowed1 is True

    # PC-2 finds the SAME operator via a different FB profile/post URL but same PH phone (+63 format) -> BLOCKED!
    same_fleet_diff_post = {
        "Operator_Name": "RAA Hauling Staff",
        "Post_URL": "https://www.facebook.com/groups/222222/posts/888002/",
        "Author_Profile_URL": "https://www.facebook.com/profile.php?id=1000999888777",
        "Phone_Number": "+63 917 555 8899",
        "Outreach_Status": "Pending",
    }
    allowed2, why2 = dumptruck_hub_client.claim_lead(same_fleet_diff_post, base_dir=pc2)
    assert allowed2 is False
    assert "PC-1-Office" in why2

    # PC-2 pulls leads on startup -> automatically receives PC-1's lead into local CSV (never starts blank!)
    dumptruck_app.bootstrap_workspace(pc2)
    dumptruck_app._sync_hub_on_startup(pc2, cdp_port=19999)
    pulled_local = (pc2 / "dumptruck_shortlist.csv").read_text(encoding="utf-8")
    assert "RAA Hauling Corp" in pulled_local


def test_error_telemetry_remote_pause_and_csv_export(live_hub: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("DUMPTRUCK_HUB_URL", "DUMPTRUCK_HUB_TOKEN", "DUMPTRUCK_WORKER_NAME"):
        monkeypatch.delenv(k, raising=False)

    pc1 = tmp_path / "pc1"
    dumptruck_app.bootstrap_workspace(pc1)
    _write_worker_env(pc1, live_hub["url"], live_hub["api_token"], "PC-1-Test")

    # 1. Push a critical failure event (e.g. Facebook checkpoint) + groups + lead
    dumptruck_hub_client.report_event(
        level="critical",
        step="facebook_gate",
        error_code="facebook_checkpoint",
        operator_name="G1 Rentals",
        message="Facebook checkpoint detected on Chrome :9227",
        detail="https://www.facebook.com/checkpoint/",
        base_dir=pc1,
    )
    dumptruck_hub_client.push_groups(
        [{"Group_ID": "999", "Group_Name": "Dump Truck PH", "Group_URL": "https://www.facebook.com/groups/999/", "Status": "Active"}],
        base_dir=pc1,
    )
    dumptruck_hub_client.push_leads(
        [{"Operator_Name": "G1 Rentals", "Truck_Capacity_CBM": "22 CBM", "Rate_PHP_Per_Day": "13500", "Outreach_Status": "Quoted"}],
        base_dir=pc1,
    )

    # 2. Watchdog pushes heartbeat
    monkeypatch.setattr(dumptruck_jobs, "_probe_cdp", lambda port: (True, "Chrome/130"))
    snap1 = dumptruck_jobs.run_watchdog(base_dir=pc1, port=9227)
    assert snap1["remote_pause"] is False
    assert not (pc1 / "data" / "PAUSE_AUTOMATION").exists()

    # 3. Admin logs in and clicks Remote Pause on PC-1-Test
    code, _, hdrs = _http_json(
        f"{live_hub['url']}/api/auth/login",
        method="POST",
        payload={"password": live_hub["admin_password"]},
    )
    assert code == 200
    cookie = hdrs.get("Set-Cookie", "").split(";")[0]

    code, pause_res, _ = _http_json(
        f"{live_hub['url']}/api/workers/pause",
        method="POST",
        payload={"worker_name": "PC-1-Test", "paused": True},
        headers={"Cookie": cookie},
    )
    assert code == 200 and pause_res["remote_pause"] is True

    # 4. Next watchdog heartbeat picks up remote_pause=True and writes PAUSE_AUTOMATION
    snap2 = dumptruck_jobs.run_watchdog(base_dir=pc1, port=9227)
    assert snap2["remote_pause"] is True
    assert (pc1 / "data" / "PAUSE_AUTOMATION").exists()

    # 5. Admin resumes -> next watchdog removes remote PAUSE_AUTOMATION cleanly
    code, res_res, _ = _http_json(
        f"{live_hub['url']}/api/workers/pause",
        method="POST",
        payload={"worker_name": "PC-1-Test", "paused": False},
        headers={"Cookie": cookie},
    )
    assert code == 200 and res_res["remote_pause"] is False
    snap3 = dumptruck_jobs.run_watchdog(base_dir=pc1, port=9227)
    assert snap3["remote_pause"] is False
    assert not (pc1 / "data" / "PAUSE_AUTOMATION").exists()

    # 6. Dashboard errors_only endpoint surfaces failure telemetry + best value price grade
    code, dash, _ = _http_json(f"{live_hub['url']}/api/dashboard?errors_only=1", headers={"Cookie": cookie})
    assert code == 200
    assert dash["errors_recent"] >= 1
    assert any(e["error_code"] == "facebook_checkpoint" for e in dash["events"])
    assert dash["leads"][0]["price_grade"]["tier"] == "tier1_best"

    # 7. Export CSV works with admin cookie
    req = urllib.request.Request(f"{live_hub['url']}/api/export.csv", headers={"Cookie": cookie})
    with urllib.request.urlopen(req, timeout=5.0) as resp:
        csv_text = resp.read().decode("utf-8-sig")
    assert resp.status == 200
    assert "G1 Rentals" in csv_text
    assert "found_by_worker" in csv_text


def test_offline_noop_when_hub_unconfigured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("DUMPTRUCK_HUB_URL", "DUMPTRUCK_HUB_TOKEN", "DUMPTRUCK_WORKER_NAME"):
        monkeypatch.delenv(k, raising=False)
    assert dumptruck_hub_client.is_hub_configured(tmp_path) is False
    assert dumptruck_hub_client.push_leads([{"Operator_Name": "X"}], base_dir=tmp_path) is None
    assert dumptruck_hub_client.pull_leads(base_dir=tmp_path) == []
    allowed, why = dumptruck_hub_client.claim_lead({"Operator_Name": "X"}, base_dir=tmp_path)
    assert allowed is True and why == "local_only"


def test_hub_retry_failed_unlocks_claim_for_second_account(live_hub: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("DUMPTRUCK_HUB_URL", "DUMPTRUCK_HUB_TOKEN", "DUMPTRUCK_WORKER_NAME"):
        monkeypatch.delenv(k, raising=False)

    pc1 = tmp_path / "pc1"
    pc2 = tmp_path / "pc2"
    _write_worker_env(pc1, live_hub["url"], live_hub["api_token"], "PC-1-Acc1")
    _write_worker_env(pc2, live_hub["url"], live_hub["api_token"], "PC-2-Acc2")

    lead = {
        "Operator_Name": "Bulacan Hauling",
        "Author_Profile_URL": "https://www.facebook.com/bulacan.hauling",
        "Outreach_Status": "Pending",
    }
    dumptruck_hub_client.push_leads([lead], base_dir=pc1)
    # PC-1 claims lead, then fails (e.g. account 1 restricted)
    ok1, _ = dumptruck_hub_client.claim_lead(lead, base_dir=pc1)
    assert ok1 is True
    dumptruck_hub_client.push_leads([{**lead, "Outreach_Status": "Failed", "DM_Status": "Restricted"}], base_dir=pc1)

    # Before retry-failed, PC-2 is blocked by PC-1's claim
    ok2_before, _ = dumptruck_hub_client.claim_lead(lead, base_dir=pc2)
    assert ok2_before is False

    # Worker / Admin triggers retry-failed -> unlocks Failed lead back to Pending & clears claim
    n_reset = dumptruck_hub_client.release_failed_leads(base_dir=pc2)
    assert n_reset == 1

    # Now PC-2 (Account 2) CAN claim and message it!
    ok2_after, _ = dumptruck_hub_client.claim_lead(lead, base_dir=pc2)
    assert ok2_after is True
