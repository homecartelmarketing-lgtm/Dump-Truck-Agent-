#!/usr/bin/env python3
"""
Dump Truck Agent Local Operations Dashboard Server (loopback-only: 127.0.0.1:8789).

Zero external dependencies (Python stdlib ThreadingHTTPServer).
Reads live Hermes cron schedules (jobs.json + ticker_heartbeat), Chrome CDP :9227,
proxy bridge status (masked), facebook_groups.csv, dumptruck_shortlist.csv,
docs/learned_playbook.md, dumptruck_state.json, and dumptruck_live.log.
"""
from __future__ import annotations

import argparse
import datetime
import json
import mimetypes
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import dumptruck_agent
import dumptruck_jobs
import dumptruck_lock
import dumptruck_paths
import dumptruck_proxy
import dumptruck_safety
import dumptruck_state

BASE_DIR = dumptruck_paths.get_app_dir()
UI_DIR = dumptruck_paths.get_ui_dir(BASE_DIR)
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8789
DEFAULT_DAILY_CAP = 5
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}

JOB_META: dict[str, tuple[str, str]] = {
    "dumptruck-autopilot": (
        "Autopilot Dispatch",
        "Discovers groups, searches 18 CBM posts & sends up to 2 Comment+DM sets (5/day cap)",
    ),
    "dumptruck-inbox-watch": (
        "Messenger Watch",
        "Reads Facebook Messenger replies, extracts PHP rental rates & sends validated follow-ups",
    ),
    "dumptruck-health-watchdog": (
        "Health Watchdog",
        "Monitors Chrome :9227 status, cooldown locks, groups & 18 CBM lead totals",
    ),
    "dumptruck-daily-learning": (
        "Hermes Daily Digest",
        "Reviews logs & quotes to update Hermes MEMORY.md and data/daily_digests/",
    ),
}


def default_hermes_profile_dir() -> Path:
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(local_app) / "hermes" / "profiles" / "dump-truck-agent"


def _read_json_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _read_debug_shots(base_dir: Path, limit: int = 10) -> list[dict[str, Any]]:
    jsonl = Path(base_dir) / "data" / "debug_shots" / "flight_recorder.jsonl"
    if not jsonl.exists():
        return []
    items: list[dict[str, Any]] = []
    try:
        for raw in jsonl.read_text(encoding="utf-8", errors="replace").splitlines()[-limit * 3 :]:
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    items.append(obj)
            except json.JSONDecodeError:
                continue
    except OSError:
        return []
    return list(reversed(items[-limit:]))


def _read_log_tail(log_path: Path, max_lines: int = 80) -> list[str]:
    if not log_path.exists():
        return []
    try:
        return log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-max_lines:]
    except Exception:
        return []


def _parse_playbook_sections(playbook_path: Path) -> dict[str, Any]:
    if not playbook_path.exists():
        return {"approved_count": 0, "approved_rules": [], "pending_rules": []}
    try:
        text = playbook_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return {"approved_count": 0, "approved_rules": [], "pending_rules": []}

    approved: list[str] = []
    pending: list[str] = []
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        low = line.lower()
        if low.startswith("### approved rules"):
            section = "approved"
            continue
        if low.startswith("### pending human review"):
            section = "pending"
            continue
        if line.startswith("##"):
            section = ""
            continue
        if not line.startswith("- "):
            continue
        item = line[2:].strip()
        if not item or item.startswith("(") or item.startswith("_Evidence:"):
            continue
        if section == "approved":
            approved.append(item)
        elif section == "pending":
            pending.append(item)
    return {"approved_count": len(approved), "approved_rules": approved, "pending_rules": pending}


def approve_playbook_rule(playbook_path: Path, rule_text: str) -> tuple[bool, str]:
    target = (rule_text or "").strip()
    if not target:
        return False, "Missing rule text"
    if not playbook_path.exists():
        return False, "Playbook file not found"

    lines = playbook_path.read_text(encoding="utf-8", errors="replace").splitlines()
    removed = False
    new_lines: list[str] = []
    section = ""
    for line in lines:
        s = line.strip()
        low = s.lower()
        if low.startswith("### approved rules"):
            section = "approved"
        elif low.startswith("### pending human review"):
            section = "pending"
        elif s.startswith("##"):
            section = ""
        if section == "pending" and s == f"- {target}" and not removed:
            removed = True
            continue
        new_lines.append(line)

    if not removed:
        return False, "Rule not found under Pending Human Review"

    out: list[str] = []
    inserted = False
    for idx, line in enumerate(new_lines):
        out.append(line)
        if not inserted and line.strip().lower().startswith("### approved rules"):
            # Insert right after existing approved bullets or right after heading
            j = idx + 1
            while j < len(new_lines) and new_lines[j].strip().startswith("- "):
                j += 1
            if j == idx + 1:
                out.append(f"- {target}")
                inserted = True
        elif not inserted and line.strip().lower().startswith("### pending human review"):
            out.insert(len(out) - 1, f"- {target}")
            inserted = True

    if not inserted:
        out.append(f"- {target}")

    playbook_path.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    return True, "Rule approved and added to Approved Rules"


def _read_hermes_jobs(profile_dir: Path) -> tuple[bool, str, list[dict[str, Any]]]:
    jobs_file = profile_dir / "cron" / "jobs.json"
    hb_file = profile_dir / "cron" / "ticker_heartbeat"
    online = False
    hb_age = ""
    if hb_file.exists():
        try:
            age = time.time() - hb_file.stat().st_mtime
            online = age < 300
            hb_age = f"{int(age)}s ago"
        except Exception:
            pass

    parsed = _read_json_file(jobs_file)
    jobs_raw = parsed.get("jobs") if isinstance(parsed.get("jobs"), list) else []
    jobs: list[dict[str, Any]] = []
    for j in jobs_raw:
        if not isinstance(j, dict):
            continue
        name = str(j.get("name") or "")
        label, desc = JOB_META.get(name, (name, ""))
        jobs.append(
            {
                "name": name,
                "label": label,
                "description": desc,
                "schedule": str(j.get("schedule_display") or j.get("schedule") or ""),
                "state": str(j.get("state") or "active"),
                "next_run_at": str(j.get("next_run_at") or ""),
                "last_run_at": str(j.get("last_run_at") or ""),
                "last_status": str(j.get("last_status") or ""),
            }
        )
    return online, hb_age, jobs


def build_dashboard_state(
    base_dir: Path = BASE_DIR,
    hermes_profile_dir: Path | None = None,
    cdp_port: int = dumptruck_agent.DEFAULT_PORT,
    probe_cdp: bool = True,
) -> dict[str, Any]:
    base_dir = Path(base_dir)
    profile_dir = Path(hermes_profile_dir) if hermes_profile_dir else default_hermes_profile_dir()
    state = dumptruck_state.load_state(base_dir / "data" / "dumptruck_state.json")
    paused, pause_why = dumptruck_safety.is_automation_paused(base_dir, state)
    cd_active, cd_reason = dumptruck_state.is_cooldown_active(state)
    pause_file_exists = (base_dir / "data" / "PAUSE_AUTOMATION").exists()

    cdp_ok, cdp_info = dumptruck_jobs._probe_cdp(cdp_port) if probe_cdp else (False, "skipped")
    lock_owner = dumptruck_lock.current_lock_owner(base_dir / "data" / "facebook_9227.lock")
    groups = dumptruck_agent.load_groups_csv(base_dir / "facebook_groups.csv")
    leads = dumptruck_agent.load_leads_csv(base_dir / "dumptruck_shortlist.csv")
    enriched_leads = []
    for r in leads:
        item = dict(r)
        item["price_grade"] = dumptruck_agent.grade_rental_lead(r)
        enriched_leads.append(item)
    playbook = _parse_playbook_sections(base_dir / "docs" / "learned_playbook.md")
    logs = _read_log_tail(base_dir / "data" / "dumptruck_live.log", max_lines=80)
    hermes_ok, hb_age, jobs = _read_hermes_jobs(profile_dir)
    scheduler_mode = "hermes" if (hermes_ok or jobs) else "none"
    builtin_sched = _read_json_file(base_dir / "data" / "builtin_scheduler.json")
    if isinstance(builtin_sched, dict) and builtin_sched.get("jobs"):
        bt_hb = float(builtin_sched.get("heartbeat_ts") or 0.0)
        bt_alive = (time.time() - bt_hb) < 180.0
        if bt_alive and not hermes_ok:
            hermes_ok = True
            hb_age = f"{int(max(0, time.time() - bt_hb))}s ago"
            jobs = list(builtin_sched.get("jobs") or [])
            scheduler_mode = "builtin"

    proxy_raw = dumptruck_proxy.resolve_proxy_url(base_dir=base_dir)
    proxy_display = "Direct"
    if proxy_raw:
        try:
            cfg = dumptruck_proxy.parse_proxy_url(proxy_raw)
            proxy_display = cfg.masked_display() if cfg else "Configured"
        except Exception:
            proxy_display = "Invalid proxy URL"

    today = datetime.date.today().isoformat()
    counts: dict[str, int] = {}
    for r in leads:
        st = (r.get("Outreach_Status") or "Pending").strip()
        counts[st] = counts.get(st, 0) + 1

    return {
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "cdp_port": cdp_port,
        "cdp_online": cdp_ok,
        "cdp_info": cdp_info,
        "hermes_online": hermes_ok,
        "hermes_heartbeat": hb_age,
        "scheduler_mode": scheduler_mode,
        "jobs": jobs,
        "proxy_display": proxy_display,
        "paused": paused,
        "pause_file": pause_file_exists,
        "pause_reason": pause_why,
        "cooldown_active": cd_active,
        "cooldown_reason": cd_reason,
        "lock_owner": lock_owner,
        "engaged_today": dumptruck_state.daily_engage_count(state, today),
        "daily_cap": dumptruck_agent.resolve_daily_cap(base_dir=base_dir),
        "loop_status": _read_json_file(base_dir / "data" / "loop_status.json"),
        "groups_total": len(groups),
        "groups_active": sum(1 for g in groups if (g.get("Status") or "Active").lower() == "active"),
        "groups": groups,
        "leads_total": len(enriched_leads),
        "lead_counts": counts,
        "leads": enriched_leads,
        "needs_human": list(reversed(state.get("needs_human") or []))[:30],
        "transcripts": list(reversed(state.get("transcripts") or []))[:20],
        "playbook": playbook,
        "logs": logs,
        "debug_shots": _read_debug_shots(base_dir, limit=10),
        "drive_status": _read_json_file(base_dir / "data" / "drive_status.json"),
    }


def _spawn_action(base_dir: Path, action: str) -> tuple[bool, str]:
    if action in ("drive_live", "inbox_live", "loop_live"):
        st = dumptruck_state.load_state(base_dir / "data" / "dumptruck_state.json")
        paused, why = dumptruck_safety.is_automation_paused(base_dir, st)
        if paused:
            return False, f"Cannot run '{action}' while paused ({why}). Click Resume Sends first!"

    cmd_map: dict[str, list[str]] = {
        "launch": dumptruck_paths.build_subcommand("agent", ["launch"], base_dir=base_dir),
        "discover": dumptruck_paths.build_subcommand("jobs", ["discover", "--max-queries", "6", "--scrolls", "3"], base_dir=base_dir),
        "search": dumptruck_paths.build_subcommand("jobs", ["harvest", "--max-groups", "5", "--scrolls", "3"], base_dir=base_dir),
        "drive_dry": dumptruck_paths.build_subcommand("jobs", ["drive", "--always-harvest"], base_dir=base_dir),
        "drive_live": dumptruck_paths.build_subcommand("jobs", ["drive", "--send", "--always-harvest"], base_dir=base_dir),
        "loop_live": dumptruck_paths.build_subcommand("jobs", ["loop", "--send"], base_dir=base_dir),
        "inbox_dry": dumptruck_paths.build_subcommand("agent", ["inbox", "--limit", "15"], base_dir=base_dir),
        "inbox_live": dumptruck_paths.build_subcommand("jobs", ["watch", "--limit", "15", "--max-replies", "8", "--send"], base_dir=base_dir),
        "watchdog": dumptruck_paths.build_subcommand("jobs", ["watchdog"], base_dir=base_dir),
    }
    cmd = cmd_map.get(action)
    if not cmd:
        return False, f"Unknown action: {action}"

    if action == "watchdog":
        dumptruck_jobs.run_watchdog(base_dir=base_dir)
        return True, "Watchdog refreshed."

    log_path = base_dir / "data" / "dumptruck_live.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fh = log_path.open("a", encoding="utf-8")
    sub_env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    kwargs: dict[str, Any] = {"cwd": str(base_dir), "stdout": log_fh, "stderr": log_fh, "env": sub_env}
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    try:
        subprocess.Popen(cmd, **kwargs)
    finally:
        log_fh.close()
    dumptruck_jobs.log_line("UI", f"Dispatched manual action '{action}'", base_dir=base_dir)
    return True, f"Started '{action}' in background. Check Live Logs for progress."


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    base_dir: Path = BASE_DIR,
    ui_dir: Path = UI_DIR,
    hermes_profile_dir: Path | None = None,
    cdp_port: int = dumptruck_agent.DEFAULT_PORT,
) -> ThreadingHTTPServer:
    root = Path(base_dir)
    static_root = Path(ui_dir).resolve()
    profile_dir = Path(hermes_profile_dir) if hermes_profile_dir else default_hermes_profile_dir()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _check_host(self) -> bool:
            host_hdr = (self.headers.get("Host") or "").split(":")[0].strip().lower()
            if host_hdr and host_hdr not in ALLOWED_HOSTS:
                self._send_json({"ok": False, "error": "Forbidden host"}, status=HTTPStatus.FORBIDDEN)
                return False
            return True

        def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 256 * 1024))
            try:
                data = json.loads(raw.decode("utf-8"))
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}

        def do_GET(self) -> None:
            if not self._check_host():
                return
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/state":
                snap = build_dashboard_state(
                    base_dir=root,
                    hermes_profile_dir=profile_dir,
                    cdp_port=cdp_port,
                    probe_cdp=True,
                )
                self._send_json(snap)
                return

            if path.startswith("/api/debug-shots/"):
                fname = Path(urllib.parse.unquote(path[len("/api/debug-shots/") :])).name
                if not fname.endswith(".png") or "/" in fname or "\\" in fname or ".." in fname:
                    self.send_error(HTTPStatus.BAD_REQUEST)
                    return
                shots_root = (root / "data" / "debug_shots").resolve()
                target = (shots_root / fname).resolve()
                if not str(target).startswith(str(shots_root)) or not target.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                raw_png = target.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(raw_png)))
                self.end_headers()
                self.wfile.write(raw_png)
                return

            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            candidate = (static_root / rel).resolve()
            if not str(candidate).startswith(str(static_root)) or not candidate.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            ctype, _ = mimetypes.guess_type(str(candidate))
            body = candidate.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            if not self._check_host():
                return
            path = urllib.parse.urlparse(self.path).path
            body = self._read_json_body()

            if path == "/api/pause":
                pf = root / "data" / "PAUSE_AUTOMATION"
                pf.parent.mkdir(parents=True, exist_ok=True)
                pf.write_text("paused via dashboard\n", encoding="utf-8")
                self._send_json({"ok": True, "message": "Live Facebook sends paused."})
                return

            if path == "/api/resume":
                pf = root / "data" / "PAUSE_AUTOMATION"
                pf.unlink(missing_ok=True)
                st_path = root / "data" / "dumptruck_state.json"
                st = dumptruck_state.load_state(st_path)
                ok_cd, msg_cd = dumptruck_state.clear_cooldown_safe(st, force=False)
                if ok_cd:
                    dumptruck_state.save_state(st, st_path)
                self._send_json({"ok": True, "message": f"Resumed live sends. {msg_cd}"})
                return

            if path == "/api/clear-cooldown":
                force = bool(body.get("force", False))
                st_path = root / "data" / "dumptruck_state.json"
                st = dumptruck_state.load_state(st_path)
                ok_cd, msg_cd = dumptruck_state.clear_cooldown_safe(st, force=force)
                if ok_cd:
                    dumptruck_state.save_state(st, st_path)
                self._send_json({"ok": ok_cd, "message": msg_cd}, status=HTTPStatus.OK if ok_cd else HTTPStatus.CONFLICT)
                return

            if path == "/api/leads/retry-failed":
                res_rf = dumptruck_agent.retry_failed_leads(
                    leads_csv=root / "dumptruck_shortlist.csv",
                    state_path=root / "data" / "dumptruck_state.json",
                    base_dir=root,
                )
                n_loc = int(res_rf.get("reset_count") or 0)
                n_stale = int(res_rf.get("stale_unlocked") or 0)
                n_cld = int(res_rf.get("cloud_reset") or 0)
                parts_m = []
                if n_loc:
                    parts_m.append(f"Reset {n_loc} failed lead(s) to Pending")
                if n_stale:
                    parts_m.append(f"unlocked {n_stale} stale Pending lead(s)")
                if n_cld:
                    parts_m.append(f"+{n_cld} unlocked in Railway Hub")
                msg = ", ".join(parts_m) if parts_m else "No Failed or stale Pending leads to retry."
                dumptruck_jobs.log_line("UI", msg, base_dir=root)
                self._send_json({**res_rf, "message": msg})
                return

            if path == "/api/account/clear-cooldown":
                st_path = root / "data" / "dumptruck_state.json"
                st = dumptruck_state.load_state(st_path)
                dumptruck_state.clear_cooldown_safe(st, force=True)
                if body.get("reset_daily_quota", True):
                    today = datetime.date.today().isoformat()
                    st.setdefault("engage_counts_by_day", {})[today] = 0
                dumptruck_state.save_state(st, st_path)
                unlocked = dumptruck_agent.release_stale_pending_claims(
                    leads_csv=root / "dumptruck_shortlist.csv",
                    state_path=st_path,
                )
                if body.get("unpause", True):
                    (root / "data" / "PAUSE_AUTOMATION").unlink(missing_ok=True)
                extra = f" Unlocked {unlocked} stale Pending lead(s)." if unlocked else ""
                msg = f"Account switch ready: 24h cooldown cleared & today's quota reset to 0 for the new Facebook account.{extra}"
                dumptruck_jobs.log_line("UI", msg, base_dir=root)
                self._send_json({"ok": True, "stale_unlocked": unlocked, "message": msg})
                return

            if path == "/api/action":
                action = str(body.get("action") or "").strip()
                ok_a, msg_a = _spawn_action(root, action)
                self._send_json({"ok": ok_a, "message": msg_a}, status=HTTPStatus.OK if ok_a else HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/groups/add":
                url = str(body.get("url") or "").strip()
                name = str(body.get("name") or "").strip()
                gid, canon = dumptruck_safety.normalize_fb_group_url(url)
                if not gid:
                    self._send_json(
                        {"ok": False, "error": "Please enter a valid https://www.facebook.com/groups/... URL"},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                g_csv = root / "facebook_groups.csv"
                existing = dumptruck_agent.load_groups_csv(g_csv)
                merged, added = dumptruck_agent.merge_groups(
                    existing,
                    [{"Group_URL": canon, "Group_Name": name or gid, "Source": "manual"}],
                )
                dumptruck_agent.save_groups_csv(g_csv, merged)
                self._send_json(
                    {"ok": True, "added": added, "message": f"Added {canon}" if added else f"Already tracked: {canon}"}
                )
                return

            if path == "/api/playbook/approve":
                rule = str(body.get("rule") or "").strip()
                ok_p, msg_p = approve_playbook_rule(root / "docs" / "learned_playbook.md", rule)
                self._send_json({"ok": ok_p, "message": msg_p}, status=HTTPStatus.OK if ok_p else HTTPStatus.BAD_REQUEST)
                return

            self._send_json({"ok": False, "error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    return ThreadingHTTPServer((host, port), Handler)


def main() -> int:
    parser = argparse.ArgumentParser(description="Dump Truck Agent Operations Dashboard")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()

    server = create_server(host=args.host, port=args.port)
    url = f"http://{args.host}:{args.port}"
    print(f"[Dump Truck UI] Listening at {url} (loopback only)")
    if args.open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
