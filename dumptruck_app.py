#!/usr/bin/env python3
"""Standalone DumpTruckAgent.exe launcher: Dashboard (:8789) + Chrome (:9227) + Built-in Manila Scheduler."""
from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

import dumptruck_agent
import dumptruck_hub_client
import dumptruck_jobs
import dumptruck_llm
import dumptruck_lock
import dumptruck_paths
import dumptruck_proxy
import dumptruck_safety
import dumptruck_state
import dumptruck_ui

MANILA_TZ = datetime.timezone(datetime.timedelta(hours=8))

STARTER_FILES: tuple[tuple[str, str], ...] = (
    ("rental_spec.txt", "rental_spec.txt"),
    ("inquiry_template.txt", "inquiry_template.txt"),
    ("groups.txt", "groups.txt"),
    (".env.example", ".env.example"),
    ("docs/learned_playbook.md", "docs/learned_playbook.md"),
    ("docs/Qwen Outreach Instructions.md", "docs/Qwen Outreach Instructions.md"),
)


def bootstrap_workspace(app_dir: Path, bundle_dir: Path | None = None) -> list[str]:
    """Ensure editable config, CSV headers, and data/ exist beside the executable without overwriting user data."""
    app_dir = Path(app_dir)
    src_root = Path(bundle_dir) if bundle_dir else dumptruck_paths.get_bundle_dir()
    created: list[str] = []

    (app_dir / "data").mkdir(parents=True, exist_ok=True)
    (app_dir / "docs").mkdir(parents=True, exist_ok=True)

    for rel_src, rel_dst in STARTER_FILES:
        dst = app_dir / rel_dst
        if dst.exists():
            continue
        for cand in (src_root / "defaults" / rel_src, src_root / rel_src):
            if cand.exists() and cand.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(cand, dst)
                created.append(rel_dst)
                break

    groups_csv = app_dir / "facebook_groups.csv"
    if not groups_csv.exists():
        dumptruck_agent.save_groups_csv(groups_csv, [])
        created.append("facebook_groups.csv")

    leads_csv = app_dir / "dumptruck_shortlist.csv"
    if not leads_csv.exists():
        dumptruck_agent.save_leads_csv(leads_csv, [])
        created.append("dumptruck_shortlist.csv")

    return created


def compute_next_run(job_id: str, now: datetime.datetime | None = None) -> datetime.datetime:
    """Compute the next scheduled Manila-time execution for a built-in cron job."""
    cur = (now or datetime.datetime.now(MANILA_TZ)).astimezone(MANILA_TZ)
    cand = cur.replace(second=0, microsecond=0) + datetime.timedelta(minutes=1)
    # Search forward up to 48 hours minute-by-minute (exact, simple, zero external cron deps)
    for _ in range(48 * 60):
        h, m = cand.hour, cand.minute
        if job_id == "dumptruck-autopilot" and 9 <= h <= 19 and m == 10:
            return cand
        if job_id == "dumptruck-inbox-watch" and ((9 <= h <= 19 and m in (5, 25, 45)) or (h == 20 and m == 5)):
            return cand
        if job_id == "dumptruck-health-watchdog" and m in (0, 15, 30, 45):
            return cand
        cand += datetime.timedelta(minutes=1)
    return cur + datetime.timedelta(hours=1)


class BuiltinScheduler:
    """Lightweight Manila-time background scheduler so DumpTruckAgent.exe works 100% without Hermes."""

    JOB_SPECS: tuple[dict[str, str], ...] = (
        {
            "id": "dumptruck-autopilot",
            "name": "dumptruck-autopilot",
            "label": "Autopilot Dispatch",
            "description": "Discovers groups, searches 18 CBM posts & sends up to 2 Comment+DM sets (5/day cap)",
            "schedule": "10 9-19 * * *",
        },
        {
            "id": "dumptruck-inbox-watch",
            "name": "dumptruck-inbox-watch",
            "label": "Messenger Watch",
            "description": "Reads Facebook Messenger replies, extracts PHP rental rates & sends validated follow-ups",
            "schedule": "5,25,45 9-20 * * *",
        },
        {
            "id": "dumptruck-health-watchdog",
            "name": "dumptruck-health-watchdog",
            "label": "Health Watchdog",
            "description": "Monitors Chrome :9227 status, cooldown locks, groups & 18 CBM lead totals",
            "schedule": "*/15 * * * *",
        },
    )

    def __init__(self, base_dir: Path, port: int = dumptruck_agent.DEFAULT_PORT, continuous: bool = False) -> None:
        self.base_dir = Path(base_dir)
        self.port = int(port)
        self.continuous = bool(continuous)
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop_proc: subprocess.Popen | None = None
        self._state: dict[str, dict[str, str]] = {}
        now = datetime.datetime.now(MANILA_TZ)
        for spec in self.JOB_SPECS:
            jid = spec["id"]
            self._state[jid] = {
                "next_run_at": compute_next_run(jid, now).isoformat(),
                "last_run_at": "",
                "last_status": "continuous" if self.continuous else "scheduled",
            }
        self._fired_slots: set[tuple[str, str]] = set()

    def snapshot(self) -> dict[str, Any]:
        jobs = []
        for spec in self.JOB_SPECS:
            st = self._state[spec["id"]]
            jobs.append(
                {
                    **spec,
                    "state": "active",
                    "next_run_at": st["next_run_at"],
                    "last_run_at": st["last_run_at"],
                    "last_status": st["last_status"],
                }
            )
        return {
            "mode": "builtin",
            "heartbeat_ts": time.time(),
            "updated_at": datetime.datetime.now(MANILA_TZ).isoformat(timespec="seconds"),
            "jobs": jobs,
        }

    def write_snapshot(self) -> None:
        out = self.base_dir / "data" / "builtin_scheduler.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            out.write_text(json.dumps(self.snapshot(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _spawn_job(self, job_id: str) -> str:
        if job_id == "dumptruck-health-watchdog":
            try:
                dumptruck_jobs.run_watchdog(base_dir=self.base_dir, port=self.port)
                return "ok"
            except Exception as exc:
                dumptruck_jobs.log_line("SCHED", f"Watchdog error: {exc}", base_dir=self.base_dir)
                return "error"

        # Serialize Chrome :9227 jobs — skip cleanly if another job already holds the CDP lock
        lock_owner = dumptruck_lock.current_lock_owner(self.base_dir / "data" / "facebook_9227.lock")
        if lock_owner:
            dumptruck_jobs.log_line(
                "SCHED",
                f"Skipped {job_id}: Chrome :{self.port} busy ({lock_owner.get('job')})",
                base_dir=self.base_dir,
            )
            return "skipped_busy"

        if job_id == "dumptruck-autopilot":
            cmd = dumptruck_paths.build_subcommand(
                "jobs",
                ["drive", "--send", "--min-pending", "5", "--always-harvest", "--batch", "2"],
                base_dir=self.base_dir,
            )
        elif job_id == "dumptruck-inbox-watch":
            cmd = dumptruck_paths.build_subcommand(
                "jobs",
                ["watch", "--limit", "15", "--max-replies", "8", "--send"],
                base_dir=self.base_dir,
            )
        else:
            return "unknown"

        log_path = self.base_dir / "data" / "dumptruck_live.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_fh = log_path.open("a", encoding="utf-8")
        sub_env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        kwargs: dict[str, Any] = {"cwd": str(self.base_dir), "stdout": log_fh, "stderr": log_fh, "env": sub_env}
        if sys.platform == "win32":
            kwargs["creationflags"] = (
                getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        try:
            subprocess.Popen(cmd, **kwargs)
            dumptruck_jobs.log_line("SCHED", f"Triggered {job_id}", base_dir=self.base_dir)
            return "triggered"
        except Exception as exc:
            dumptruck_jobs.log_line("SCHED", f"Failed to trigger {job_id}: {exc}", base_dir=self.base_dir)
            return "error"
        finally:
            log_fh.close()

    def _ensure_continuous_loop(self) -> None:
        if not self.continuous:
            return
        if self._loop_proc is not None and self._loop_proc.poll() is None:
            return
        paused, _ = dumptruck_safety.is_automation_paused(
            self.base_dir, dumptruck_state.load_state(self.base_dir / "data" / "dumptruck_state.json")
        )
        if paused:
            return
        rest_raw = dumptruck_agent._read_env_setting("DUMPTRUCK_LOOP_REST_SEC", "90", base_dir=self.base_dir)
        cmd = dumptruck_paths.build_subcommand(
            "jobs",
            ["--port", str(self.port), "loop", "--send", "--rest", rest_raw],
            base_dir=self.base_dir,
        )
        log_path = self.base_dir / "data" / "dumptruck_live.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_fh = log_path.open("a", encoding="utf-8")
        sub_env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        kwargs: dict[str, Any] = {"cwd": str(self.base_dir), "stdout": log_fh, "stderr": log_fh, "env": sub_env}
        if sys.platform == "win32":
            kwargs["creationflags"] = (
                getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        try:
            self._loop_proc = subprocess.Popen(cmd, **kwargs)
            dumptruck_jobs.log_line("SCHED", f"Started continuous Safe High-Volume loop (pid={self._loop_proc.pid})", base_dir=self.base_dir)
        except Exception as exc:
            dumptruck_jobs.log_line("SCHED", f"Failed to start continuous loop: {exc}", base_dir=self.base_dir)
        finally:
            log_fh.close()

    def _tick(self, now: datetime.datetime | None = None) -> None:
        cur = (now or datetime.datetime.now(MANILA_TZ)).astimezone(MANILA_TZ)
        slot_key = cur.strftime("%Y-%m-%d %H:%M")
        h, m = cur.hour, cur.minute

        if self.continuous:
            self._ensure_continuous_loop()
            if m in (0, 15, 30, 45) and ("dumptruck-health-watchdog", slot_key) not in self._fired_slots:
                self._fired_slots.add(("dumptruck-health-watchdog", slot_key))
                self._spawn_job("dumptruck-health-watchdog")
            for spec in self.JOB_SPECS:
                jid = spec["id"]
                self._state[jid]["next_run_at"] = compute_next_run(jid, cur).isoformat()
                self._state[jid]["last_status"] = "continuous"
            self.write_snapshot()
            return

        due: list[str] = []
        if 9 <= h <= 19 and m == 10:
            due.append("dumptruck-autopilot")
        if (9 <= h <= 19 and m in (5, 25, 45)) or (h == 20 and m == 5):
            due.append("dumptruck-inbox-watch")
        if m in (0, 15, 30, 45):
            due.append("dumptruck-health-watchdog")

        for jid in due:
            if (jid, slot_key) in self._fired_slots:
                continue
            self._fired_slots.add((jid, slot_key))
            status = self._spawn_job(jid)
            self._state[jid]["last_run_at"] = cur.isoformat(timespec="seconds")
            self._state[jid]["last_status"] = status

        for spec in self.JOB_SPECS:
            jid = spec["id"]
            self._state[jid]["next_run_at"] = compute_next_run(jid, cur).isoformat()

        # Trim fired slot cache once per day
        if len(self._fired_slots) > 500:
            today_prefix = cur.strftime("%Y-%m-%d")
            self._fired_slots = {pair for pair in self._fired_slots if pair[1].startswith(today_prefix)}

        self.write_snapshot()

    def start(self) -> None:
        # Run an initial watchdog snapshot right away so the dashboard opens with fresh status
        try:
            dumptruck_jobs.run_watchdog(base_dir=self.base_dir, port=self.port)
        except Exception:
            pass
        self.write_snapshot()

        def _loop() -> None:
            while not self._stop_evt.is_set():
                try:
                    self._tick()
                except Exception as exc:
                    dumptruck_jobs.log_line("SCHED", f"Tick error: {exc}", base_dir=self.base_dir)
                self._stop_evt.wait(15.0)

        self._thread = threading.Thread(target=_loop, name="dumptruck-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        if self._loop_proc is not None and self._loop_proc.poll() is None:
            try:
                self._loop_proc.terminate()
                self._loop_proc.wait(timeout=3.0)
            except Exception:
                try:
                    self._loop_proc.kill()
                except Exception:
                    pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1.0):
            return True
    except OSError:
        return False


def _sync_hub_on_startup(app_dir: Path, cdp_port: int) -> None:
    """Pull cloud leads into local CSV so new PCs never start blank, then push local rows & initial heartbeat."""
    if not dumptruck_hub_client.is_hub_configured(app_dir):
        return
    hub_url, _, worker_name = dumptruck_hub_client.resolve_hub_config(app_dir)
    print(f"  [OK] Railway Hub sync enabled ({hub_url} | worker={worker_name})")
    try:
        leads_csv = app_dir / "dumptruck_shortlist.csv"
        groups_csv = app_dir / "facebook_groups.csv"
        local_leads = dumptruck_agent.load_leads_csv(leads_csv)
        cloud_leads = dumptruck_hub_client.pull_leads(base_dir=app_dir)
        pulled_new = 0
        for row in cloud_leads:
            if dumptruck_agent.merge_lead(local_leads, row):
                pulled_new += 1
        if pulled_new:
            dumptruck_agent.save_leads_csv(leads_csv, local_leads)
        if local_leads:
            dumptruck_hub_client.push_leads(local_leads, base_dir=app_dir)
        local_groups = dumptruck_agent.load_groups_csv(groups_csv)
        if local_groups:
            dumptruck_hub_client.push_groups(local_groups, base_dir=app_dir)
        cdp_ok, _ = dumptruck_jobs._probe_cdp(cdp_port)
        dumptruck_hub_client.push_heartbeat(
            phase="starting",
            cdp_online=cdp_ok,
            leads_total=len(local_leads),
            groups_total=len(local_groups),
            daily_cap=dumptruck_agent.resolve_daily_cap(base_dir=app_dir),
            base_dir=app_dir,
        )
        print(f"  [OK] Cloud DB synced (pulled +{pulled_new} leads, total {len(local_leads)} leads / {len(local_groups)} groups)")
    except Exception as exc:
        print(f"  [Warn] Railway Hub startup sync deferred (offline-first): {exc}")


def _run_standalone(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="DumpTruckAgent", description="Standalone Dump Truck Agent Desktop App")
    parser.add_argument("--host", default=dumptruck_ui.DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=dumptruck_ui.DEFAULT_PORT)
    parser.add_argument("--cdp-port", type=int, default=dumptruck_agent.DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the dashboard in browser")
    parser.add_argument("--no-chrome", action="store_true", help="Do not auto-launch Chrome :9227 on startup")
    parser.add_argument("--no-scheduler", action="store_true", help="Disable built-in background scheduler")
    parser.add_argument("--schedule-only", action="store_true", help="Use hourly cron schedule instead of continuous loop")
    args = parser.parse_args(argv)

    app_dir = dumptruck_paths.get_app_dir()
    ui_dir = dumptruck_paths.get_ui_dir(app_dir)
    created = bootstrap_workspace(app_dir)

    print("============================================================")
    print("  Dump Truck Agent — 10W >=18 CBM Facebook Dispatch (EXE)")
    print("============================================================")
    print(f"  Workspace : {app_dir}")
    print(f"  Dashboard : http://{args.host}:{args.port}")
    print(f"  Chrome CDP: http://127.0.0.1:{args.cdp_port}")
    if created:
        print(f"  Created   : {', '.join(created)}")

    api_key, _ = dumptruck_llm.load_qwen_credentials(env_path=app_dir / ".env")
    if not api_key:
        print("")
        print("  [!] API KEY MISSING: Copy '.env.example' to '.env' in this folder")
        print("      and set ALIBABA_TOKEN_PLAN_API_KEY=... (your Qwen / DashScope key),")
        print("      then restart DumpTruckAgent.exe.")
    print("")

    # Auto-launch dedicated Facebook Chrome (:9227) if offline
    if not args.no_chrome:
        try:
            cdp_ok, _ = dumptruck_jobs._probe_cdp(args.cdp_port)
            if not cdp_ok:
                launch_args = argparse.Namespace(port=args.cdp_port, profile_dir="")
                dumptruck_agent.run_launch(launch_args)
        except Exception as exc:
            print(f"  [Warn] Could not auto-launch Chrome :{args.cdp_port}: {exc}")

    # Sync with Railway Hub PostgreSQL DB if configured (non-blocking, offline-first)
    _sync_hub_on_startup(app_dir, args.cdp_port)

    # If dashboard is already running on :8789, just open browser cleanly instead of failing with WinError 10048
    url = f"http://{args.host}:{args.port}"
    if _port_open(args.host, args.port):
        print(f"  [OK] Dashboard is already running at {url} — opening browser...")
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    scheduler: BuiltinScheduler | None = None
    if not args.no_scheduler:
        cont_env = dumptruck_agent._read_env_setting("DUMPTRUCK_CONTINUOUS_MODE", "1", base_dir=app_dir).lower()
        use_cont = (not args.schedule_only) and cont_env not in ("0", "false", "no", "off")
        cap = dumptruck_agent.resolve_daily_cap(base_dir=app_dir)
        start_h, end_h = dumptruck_agent.resolve_active_hours(base_dir=app_dir)
        scheduler = BuiltinScheduler(base_dir=app_dir, port=args.cdp_port, continuous=use_cont)
        scheduler.start()
        if use_cont:
            cap_str = "UNLIMITED" if cap == 0 else f"{cap}/day"
            print(f"  [OK] Continuous Safe High-Volume Loop active (Search: Unlimited | Cold DMs: {cap_str} | Replies: Unlimited | {start_h:02d}:00-{end_h:02d}:00 Manila)")
        else:
            print("  [OK] Built-in Manila scheduler active (Autopilot :10 9-19, Inbox :05/:25/:45, Watchdog */15)")

    server = dumptruck_ui.create_server(
        host=args.host,
        port=args.port,
        base_dir=app_dir,
        ui_dir=ui_dir,
        cdp_port=args.cdp_port,
    )
    print(f"  [OK] Dashboard live at {url}")
    print("  Keep this window open while the agent runs. Press Ctrl+C to stop.")
    print("")

    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[DumpTruckAgent] Shutting down cleanly...")
    finally:
        if scheduler:
            scheduler.stop()
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] in ("agent", "jobs", "proxy", "ui"):
        sub, rest = raw[0], raw[1:]
        if sub == "agent":
            return int(dumptruck_agent.main(rest) or 0)
        if sub == "jobs":
            return int(dumptruck_jobs.main(rest) or 0)
        if sub == "proxy":
            sys.argv = ["dumptruck_proxy.py", *rest]
            return int(dumptruck_proxy.main() or 0)
        if sub == "ui":
            sys.argv = ["dumptruck_ui.py", *rest]
            return int(dumptruck_ui.main() or 0)

    if raw and raw[0] == "run":
        raw = raw[1:]
    return _run_standalone(raw)


if __name__ == "__main__":
    raise SystemExit(main())
