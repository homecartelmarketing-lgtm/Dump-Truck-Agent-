import argparse
import datetime
from pathlib import Path


def test_env_config_resolvers_daily_cap_and_active_hours(tmp_path: Path, monkeypatch):
    import dumptruck_agent
    import dumptruck_jobs

    monkeypatch.delenv("DUMPTRUCK_DAILY_CAP", raising=False)
    monkeypatch.delenv("DUMPTRUCK_ACTIVE_HOURS", raising=False)
    monkeypatch.delenv("DUMPTRUCK_SEND_DELAY_SEC", raising=False)

    # Defaults: Safe High-Volume (20/day, 8-21 Manila, 115s delay)
    assert dumptruck_agent.resolve_daily_cap(base_dir=tmp_path) == 20
    assert dumptruck_agent.resolve_active_hours(base_dir=tmp_path) == (8, 21)
    assert dumptruck_agent.resolve_send_delay(base_dir=tmp_path) == 115.0

    # .env override to unlimited (0) and 24/7 (0-24)
    (tmp_path / ".env").write_text(
        "DUMPTRUCK_DAILY_CAP=0\nDUMPTRUCK_ACTIVE_HOURS=0-24\nDUMPTRUCK_SEND_DELAY_SEC=90\n",
        encoding="utf-8",
    )
    assert dumptruck_agent.resolve_daily_cap(base_dir=tmp_path) == 0
    assert dumptruck_agent.resolve_active_hours(base_dir=tmp_path) == (0, 24)
    assert dumptruck_agent.resolve_send_delay(base_dir=tmp_path) == 90.0

    tz = dumptruck_jobs.MANILA_TZ
    assert dumptruck_jobs.is_within_active_hours(datetime.datetime(2026, 12, 15, 3, 0, tzinfo=tz), base_dir=tmp_path) is True

    (tmp_path / ".env").write_text("DUMPTRUCK_ACTIVE_HOURS=8-21\n", encoding="utf-8")
    assert dumptruck_jobs.is_within_active_hours(datetime.datetime(2026, 12, 15, 14, 0, tzinfo=tz), base_dir=tmp_path) is True
    assert dumptruck_jobs.is_within_active_hours(datetime.datetime(2026, 12, 15, 22, 0, tzinfo=tz), base_dir=tmp_path) is False


def test_marketplace_profile_normalization_and_duplicate_lead_blocking():
    import dumptruck_agent

    norm = dumptruck_agent.normalize_scraped_post(
        {
            "post_url": "",
            "group_name": "Construction Materials & Hauling Philippines",
            "author_name": "Andrei Bondoc",
            "author_profile_url": "https://www.facebook.com/marketplace/profile/61591837016987/",
            "post_text": "10-Wheeler Dump Truck (20-26 CBM) FOR RENT",
        }
    )
    assert norm["author_profile_url"] == "https://www.facebook.com/profile.php?id=61591837016987"
    assert norm["profile_uid"] == "61591837016987"

    rows: list[dict[str, str]] = []
    assert dumptruck_agent.merge_lead(
        rows,
        {
            "Operator_Name": "Andrei Bondoc",
            "Author_Profile_URL": "https://www.facebook.com/profile.php?id=61591837016987",
            "Truck_Capacity_CBM": "20-26",
        },
    ) is True
    # Marketplace URL for same UID must be rejected as duplicate!
    assert dumptruck_agent.merge_lead(
        rows,
        {
            "Operator_Name": "Andrei Bondoc",
            "Author_Profile_URL": "https://www.facebook.com/marketplace/profile/61591837016987",
            "Truck_Capacity_CBM": "20-26",
        },
    ) is False
    assert len(rows) == 1


def test_drive_supports_unlimited_cap_and_always_harvest(tmp_path: Path, monkeypatch):
    import dumptruck_agent
    import dumptruck_jobs
    import dumptruck_state

    # Pre-seed 1 active group and 6 pending leads + 10 already sent today
    dumptruck_agent.save_groups_csv(
        tmp_path / "facebook_groups.csv",
        [{"Group_ID": "123", "Group_Name": "Dump Truck PH", "Group_URL": "https://www.facebook.com/groups/123/", "Status": "Active"}],
    )
    dumptruck_agent.save_leads_csv(
        tmp_path / "dumptruck_shortlist.csv",
        [{"Rank": str(i), "Operator_Name": f"Op {i}", "Outreach_Status": "Pending"} for i in range(1, 7)],
    )
    st_path = tmp_path / "data" / "dumptruck_state.json"
    st = dumptruck_state.load_state(st_path)
    today = datetime.date.today().isoformat()
    st["engage_counts_by_day"][today] = 10
    dumptruck_state.save_state(st, st_path)

    called = {"search": 0, "engage_limit": 0}

    async def fake_search(args):
        called["search"] += 1
        return [{"Operator_Name": "New Lead"}], ""

    async def fake_engage(args):
        called["engage_limit"] = args.limit
        return {"sent": args.limit, "previewed": 0, "skipped": 0, "stop": ""}

    monkeypatch.setattr(dumptruck_agent, "run_search", fake_search)
    monkeypatch.setattr(dumptruck_agent, "run_engage", fake_engage)
    monkeypatch.setattr(dumptruck_jobs, "maybe_recover_login_cooldown", lambda s, *a, **kw: s)

    args = argparse.Namespace(
        port=9227,
        profile_dir="",
        base_dir=str(tmp_path),
        send=True,
        min_pending=5,
        always_harvest=True,
        batch=3,
        daily_cap=0,  # UNLIMITED
        delay=10.0,
        max_groups=3,
        scrolls=2,
        mode="both",
        backend="qwen",
        no_llm=True,
        no_pages=True,
        no_marketplace=True,
        ignore_pause=True,
    )
    snap = dumptruck_jobs.run_drive(args)
    assert called["search"] == 1
    assert called["engage_limit"] == 3
    assert snap["sent_now"] == 3
    assert snap["harvested"] == 1
    assert snap["stop"] == ""


def test_loop_stops_cleanly_when_paused_and_dashboard_shows_unlimited(tmp_path: Path, monkeypatch):
    import dumptruck_jobs
    import dumptruck_ui

    (tmp_path / "data").mkdir(parents=True)
    (tmp_path / "data" / "PAUSE_AUTOMATION").write_text("paused", encoding="utf-8")
    (tmp_path / ".env").write_text("DUMPTRUCK_DAILY_CAP=0\n", encoding="utf-8")

    args = argparse.Namespace(
        port=9227,
        profile_dir="",
        base_dir=str(tmp_path),
        send=True,
        min_pending=5,
        batch=2,
        daily_cap=0,
        delay=10.0,
        rest=15.0,
        break_every=4,
        break_sec=60.0,
        inbox_every=2,
        max_groups=2,
        scrolls=2,
        max_cycles=1,
        mode="both",
        no_pages=True,
        no_marketplace=True,
        backend="qwen",
        no_llm=True,
    )
    summary = dumptruck_jobs.run_loop(args)
    assert "PAUSE_AUTOMATION" in summary["stop"]
    assert summary["sent"] == 0

    monkeypatch.delenv("DUMPTRUCK_DAILY_CAP", raising=False)
    ui_state = dumptruck_ui.build_dashboard_state(base_dir=tmp_path, hermes_profile_dir=tmp_path / "no-hermes", probe_cdp=False)
    assert ui_state["daily_cap"] == 0


def test_cdp_session_auto_accepts_leave_site_beforeunload_dialog():
    import asyncio
    import json
    import dumptruck_agent

    class FakeWS:
        def __init__(self):
            self.sent = []
            self._queue = [
                json.dumps({"method": "Page.javascriptDialogOpening", "params": {"type": "beforeunload", "message": ""}}),
                json.dumps({"id": 1, "result": {"frameId": "main"}}),
            ]

        async def send(self, msg: str):
            self.sent.append(json.loads(msg))

        async def recv(self) -> str:
            return self._queue.pop(0)

    cdp = dumptruck_agent.CDPSession("ws://fake")
    cdp.ws = FakeWS()
    res = asyncio.run(cdp.send("Page.navigate", {"url": "https://www.facebook.com/"}))
    assert res == {"frameId": "main"}
    dialog_calls = [m for m in cdp.ws.sent if m.get("method") == "Page.handleJavaScriptDialog"]
    assert len(dialog_calls) == 1
    assert dialog_calls[0]["params"] == {"accept": True}
