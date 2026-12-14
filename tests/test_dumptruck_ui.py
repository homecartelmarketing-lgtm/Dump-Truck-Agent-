import json
import threading
import urllib.error
import urllib.request
from pathlib import Path


def _http_json(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_dashboard_state_and_endpoints(tmp_path: Path):
    import dumptruck_agent
    import dumptruck_ui

    dumptruck_agent.save_groups_csv(
        tmp_path / "facebook_groups.csv",
        [
            {
                "Group_ID": "dtph",
                "Group_Name": "Dump Truck Rental PH",
                "Group_URL": "https://www.facebook.com/groups/dtph/",
                "Status": "Active",
                "Matching_Posts_Found": "3",
            }
        ],
    )
    dumptruck_agent.save_leads_csv(
        tmp_path / "dumptruck_shortlist.csv",
        [
            {
                "Rank": "1",
                "Operator_Name": "Luzon 18CBM Fleet",
                "Group_Name": "Dump Truck Rental PH",
                "Truck_Capacity_CBM": "18",
                "Truck_Type": "HOWO 10W",
                "Unit_Count": "5",
                "Location": "Pampanga",
                "Rate_PHP_Per_Month": "180000",
                "Driver_Included": "Yes",
                "Fuel_Included": "No",
                "Outreach_Status": "Quoted",
            }
        ],
    )
    pb = tmp_path / "docs" / "learned_playbook.md"
    pb.parent.mkdir(parents=True, exist_ok=True)
    pb.write_text(
        "# Playbook\n\n### Approved Rules\n- Ask driver and diesel.\n\n### Pending Human Review\n- Confirm 18 CBM water-level capacity.\n",
        encoding="utf-8",
    )

    ui_dir = tmp_path / "ui"
    ui_dir.mkdir(parents=True, exist_ok=True)
    (ui_dir / "index.html").write_text("<html><body>Dump Truck Dispatch</body></html>", encoding="utf-8")

    server = dumptruck_ui.create_server(
        host="127.0.0.1",
        port=0,
        base_dir=tmp_path,
        ui_dir=ui_dir,
        hermes_profile_dir=tmp_path / "hermes_profile",
    )
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    try:
        # 1. Serves UI HTML
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            assert resp.status == 200
            assert "Dump Truck Dispatch" in resp.read().decode("utf-8")

        # 2. GET /api/state returns groups, leads, playbook, and pause status
        code, st = _http_json(f"http://127.0.0.1:{port}/api/state")
        assert code == 200
        assert st["groups_total"] == 1
        assert st["leads_total"] == 1
        assert st["leads"][0]["Operator_Name"] == "Luzon 18CBM Fleet"
        assert st["playbook"]["approved_count"] == 1
        assert len(st["playbook"]["pending_rules"]) == 1

        # 3. POST /api/pause blocks live action immediately with clear warning, then /api/resume unblocks
        code_p, res_p = _http_json(f"http://127.0.0.1:{port}/api/pause", method="POST", payload={})
        assert code_p == 200 and res_p["ok"] is True
        assert (tmp_path / "data" / "PAUSE_AUTOMATION").exists()

        code_blocked, res_blocked = _http_json(
            f"http://127.0.0.1:{port}/api/action",
            method="POST",
            payload={"action": "drive_live"},
        )
        assert code_blocked == 400
        assert "paused" in res_blocked["message"].lower()

        code_r, res_r = _http_json(f"http://127.0.0.1:{port}/api/resume", method="POST", payload={})
        assert code_r == 200 and res_r["ok"] is True
        assert not (tmp_path / "data" / "PAUSE_AUTOMATION").exists()

        # 4. POST /api/groups/add validates Facebook group URL and adds to CSV
        code_g, res_g = _http_json(
            f"http://127.0.0.1:{port}/api/groups/add",
            method="POST",
            payload={"url": "https://www.facebook.com/groups/heavyequipmentph/", "name": "Heavy Equipment PH"},
        )
        assert code_g == 200 and res_g["ok"] is True
        assert len(dumptruck_agent.load_groups_csv(tmp_path / "facebook_groups.csv")) == 2

        # Rejects non-Facebook group URL
        code_bad, _ = _http_json(
            f"http://127.0.0.1:{port}/api/groups/add",
            method="POST",
            payload={"url": "https://evil.example.com/groups/123"},
        )
        assert code_bad == 400

        # 5. POST /api/playbook/approve moves rule from Pending to Approved
        code_a, res_a = _http_json(
            f"http://127.0.0.1:{port}/api/playbook/approve",
            method="POST",
            payload={"rule": "Confirm 18 CBM water-level capacity."},
        )
        assert code_a == 200 and res_a["ok"] is True
        _, st2 = _http_json(f"http://127.0.0.1:{port}/api/state")
        assert st2["playbook"]["approved_count"] == 2
        assert len(st2["playbook"]["pending_rules"]) == 0
    finally:
        server.shutdown()
        server.server_close()
