import argparse
import json
from pathlib import Path


def test_watchdog_writes_snapshot_json(tmp_path: Path, monkeypatch):
    import dumptruck_agent
    import dumptruck_jobs

    dumptruck_agent.save_groups_csv(
        tmp_path / "facebook_groups.csv",
        [{"Group_ID": "dtph", "Group_Name": "DT PH", "Group_URL": "https://www.facebook.com/groups/dtph/", "Status": "Active"}],
    )
    dumptruck_agent.save_leads_csv(
        tmp_path / "dumptruck_shortlist.csv",
        [
            {"Rank": "1", "Operator_Name": "Op A", "Outreach_Status": "Pending"},
            {"Rank": "2", "Operator_Name": "Op B", "Outreach_Status": "Quoted", "Rate_PHP_Per_Month": "180000"},
        ],
    )
    monkeypatch.setattr(dumptruck_jobs, "_probe_cdp", lambda port: (False, "offline"))

    snap = dumptruck_jobs.run_watchdog(base_dir=tmp_path, port=9227)
    assert snap["cdp_port"] == 9227
    assert snap["cdp_online"] is False
    assert snap["groups_total"] == 1
    assert snap["csv_total"] == 2
    assert snap["csv_counts"]["Pending"] == 1
    assert snap["csv_counts"]["Quoted"] == 1

    out_file = tmp_path / "data" / "watchdog_status.json"
    assert out_file.exists()
    parsed = json.loads(out_file.read_text(encoding="utf-8"))
    assert parsed["csv_total"] == 2


def test_drive_skips_when_paused_and_writes_drive_status(tmp_path: Path):
    import dumptruck_jobs

    pause = tmp_path / "data" / "PAUSE_AUTOMATION"
    pause.parent.mkdir(parents=True, exist_ok=True)
    pause.write_text("paused", encoding="utf-8")

    args = argparse.Namespace(
        base_dir=str(tmp_path),
        port=9227,
        profile_dir="",
        send=True,
        min_pending=5,
        batch=2,
        daily_cap=5,
        delay=1.0,
        max_groups=3,
        mode="both",
        backend="qwen",
        no_llm=True,
        ignore_pause=False,
    )
    snap = dumptruck_jobs.run_drive(args)
    assert snap["skipped"] is True
    assert "PAUSE_AUTOMATION" in snap["stop"]
    assert (tmp_path / "data" / "drive_status.json").exists()


def test_drive_respects_daily_cap_and_tops_up_when_pending_low(tmp_path: Path, monkeypatch):
    import dumptruck_agent
    import dumptruck_jobs

    dumptruck_agent.save_groups_csv(
        tmp_path / "facebook_groups.csv",
        [{"Group_ID": "g1", "Group_Name": "G1", "Group_URL": "https://www.facebook.com/groups/g1/", "Status": "Active"}],
    )
    dumptruck_agent.save_leads_csv(tmp_path / "dumptruck_shortlist.csv", [])

    calls = {"search": 0, "engage": 0}

    async def fake_search(a):
        calls["search"] += 1
        leads = dumptruck_agent.load_leads_csv(Path(a.csv))
        dumptruck_agent.merge_lead(leads, {"Operator_Name": "New 18CBM Operator", "Post_URL": "https://www.facebook.com/groups/g1/posts/1"})
        dumptruck_agent.save_leads_csv(Path(a.csv), leads)
        return [leads[-1]], ""

    async def fake_engage(a):
        calls["engage"] += 1
        return {"previewed": 0, "sent": 1, "skipped": 0, "stop": ""}

    monkeypatch.setattr(dumptruck_agent, "run_search", fake_search)
    monkeypatch.setattr(dumptruck_agent, "run_engage", fake_engage)

    args = argparse.Namespace(
        base_dir=str(tmp_path),
        port=9227,
        profile_dir="",
        send=True,
        min_pending=5,
        batch=2,
        daily_cap=5,
        delay=1.0,
        max_groups=3,
        mode="both",
        backend="qwen",
        no_llm=True,
        ignore_pause=False,
    )
    snap = dumptruck_jobs.run_drive(args)
    assert snap["skipped"] is False
    assert calls["search"] == 1
    assert calls["engage"] == 1
    assert snap["harvested"] == 1
    assert snap["sent_now"] == 1


def test_keyword_rotation_wraps_cleanly():
    import dumptruck_jobs

    st = {"keyword_index": 0}
    seen = [dumptruck_jobs.next_keyword(st) for _ in range(len(dumptruck_jobs.SEARCH_KEYWORDS) + 1)]
    assert seen[0] == seen[-1]
    assert len(set(seen)) == len(dumptruck_jobs.SEARCH_KEYWORDS)
