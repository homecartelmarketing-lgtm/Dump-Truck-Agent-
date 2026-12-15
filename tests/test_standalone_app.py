import datetime
from pathlib import Path


def test_dumptruck_paths_source_and_frozen_subcommand(monkeypatch, tmp_path: Path):
    import dumptruck_paths

    # Source mode builds [python, script, *args]
    argv = dumptruck_paths.build_subcommand("jobs", ["drive", "--send"], base_dir=tmp_path)
    assert argv[1].endswith("dumptruck_jobs.py")
    assert argv[2:] == ["drive", "--send"]

    # Frozen mode builds [DumpTruckAgent.exe, module_key, *args]
    fake_exe = tmp_path / "DumpTruckAgent.exe"
    monkeypatch.setattr(dumptruck_paths.sys, "frozen", True, raising=False)
    monkeypatch.setattr(dumptruck_paths.sys, "executable", str(fake_exe))
    monkeypatch.setattr(dumptruck_paths.sys, "_MEIPASS", str(tmp_path / "_meipass"), raising=False)

    assert dumptruck_paths.get_app_dir() == fake_exe.resolve().parent
    assert dumptruck_paths.get_bundle_dir() == (tmp_path / "_meipass")
    frozen_cmd = dumptruck_paths.build_subcommand("agent", ["launch"], base_dir=tmp_path)
    assert frozen_cmd == [str(fake_exe), "agent", "launch"]


def test_bootstrap_workspace_preserves_existing_files(tmp_path: Path):
    import dumptruck_app

    bundle = tmp_path / "bundle"
    (bundle / "defaults" / "docs").mkdir(parents=True)
    (bundle / "defaults" / "rental_spec.txt").write_text("DEFAULT SPEC", encoding="utf-8")
    (bundle / "defaults" / "inquiry_template.txt").write_text("DEFAULT TPL", encoding="utf-8")
    (bundle / "defaults" / "groups.txt").write_text("QUERY: dump truck", encoding="utf-8")
    (bundle / "defaults" / ".env.example").write_text("OPENAI_API_KEY=", encoding="utf-8")
    (bundle / "defaults" / "docs" / "learned_playbook.md").write_text("# Playbook", encoding="utf-8")

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    # Pre-existing custom spec must NOT be overwritten
    (app_dir / "rental_spec.txt").write_text("MY CUSTOM SPEC", encoding="utf-8")

    created = dumptruck_app.bootstrap_workspace(app_dir, bundle_dir=bundle)
    assert (app_dir / "rental_spec.txt").read_text(encoding="utf-8") == "MY CUSTOM SPEC"
    assert "rental_spec.txt" not in created
    assert (app_dir / "inquiry_template.txt").exists()
    assert (app_dir / "dumptruck_shortlist.csv").exists()
    assert (app_dir / "facebook_groups.csv").exists()


def test_builtin_scheduler_next_run_and_dashboard_integration(tmp_path: Path):
    import dumptruck_app
    import dumptruck_ui

    tz = dumptruck_app.MANILA_TZ
    t0 = datetime.datetime(2026, 12, 15, 9, 7, 0, tzinfo=tz)
    nxt_auto = dumptruck_app.compute_next_run("dumptruck-autopilot", t0)
    assert (nxt_auto.hour, nxt_auto.minute) == (9, 10)

    nxt_inbox = dumptruck_app.compute_next_run("dumptruck-inbox-watch", t0)
    assert (nxt_inbox.hour, nxt_inbox.minute) == (9, 25)

    nxt_wd = dumptruck_app.compute_next_run("dumptruck-health-watchdog", t0)
    assert (nxt_wd.hour, nxt_wd.minute) == (9, 15)

    # After 19:10 Manila, autopilot rolls cleanly to next morning 09:10
    t_late = datetime.datetime(2026, 12, 15, 19, 15, 0, tzinfo=tz)
    nxt_morning = dumptruck_app.compute_next_run("dumptruck-autopilot", t_late)
    assert (nxt_morning.day, nxt_morning.hour, nxt_morning.minute) == (16, 9, 10)

    # Writing builtin_scheduler.json surfaces scheduler_mode="builtin" in dashboard state when Hermes is absent
    sched = dumptruck_app.BuiltinScheduler(base_dir=tmp_path)
    sched.write_snapshot()
    state = dumptruck_ui.build_dashboard_state(
        base_dir=tmp_path,
        hermes_profile_dir=tmp_path / "no-hermes",
        probe_cdp=False,
    )
    assert state["scheduler_mode"] == "builtin"
    assert state["hermes_online"] is True
    assert len(state["jobs"]) == 3


def test_qwen_credentials_unpack_matches_standalone_app(tmp_path: Path):
    import dumptruck_llm

    env_file = tmp_path / ".env"
    env_file.write_text(
        "ALIBABA_TOKEN_PLAN_API_KEY=test-key\nALIBABA_TOKEN_PLAN_BASE_URL=https://example.com/v1\n",
        encoding="utf-8",
    )
    api_key, base_url = dumptruck_llm.load_qwen_credentials(env_path=env_file)
    assert api_key == "test-key"
    assert base_url == "https://example.com/v1"
