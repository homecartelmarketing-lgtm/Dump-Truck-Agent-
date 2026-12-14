#!/usr/bin/env python3
"""Background job entrypoints for Dump Truck Agent Hermes crons."""
from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import urllib.request
from pathlib import Path
from typing import Any

import dumptruck_agent
import dumptruck_llm
import dumptruck_lock
import dumptruck_safety
import dumptruck_state

BASE_DIR = Path(__file__).resolve().parent

SEARCH_KEYWORDS = [
    "10 wheeler 18 cbm dump truck for rent",
    "10 wheeler 20 cbm dump truck for rent",
    "10 wheeler 22 cbm dump truck for rent",
    "18bm 10 wheeler dump truck for rent",
    "howo 10 wheeler 18 cbm dump truck for rent",
    "shacman 10 wheeler dump truck for rent",
    "18 cubic 10 wheeler dump truck hauling philippines",
    "20 cbm dump truck for rent philippines",
]


def log_line(tag: str, msg: str, base_dir: Path | None = None) -> None:
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp}] [{tag}] {msg}"
    print(line, flush=True)
    log_path = Path(base_dir or BASE_DIR) / "data" / "dumptruck_live.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def next_keyword(state: dict[str, Any]) -> str:
    idx = int(state.get("keyword_index") or 0) % len(SEARCH_KEYWORDS)
    kw = SEARCH_KEYWORDS[idx]
    state["keyword_index"] = (idx + 1) % len(SEARCH_KEYWORDS)
    return kw


def _probe_cdp(port: int) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return True, str(data.get("Browser") or "online")
    except Exception as exc:
        return False, str(exc)


def run_watchdog(base_dir: Path = BASE_DIR, port: int = 9227) -> dict[str, Any]:
    base_dir = Path(base_dir)
    state_path = base_dir / "data" / "dumptruck_state.json"
    state = dumptruck_state.load_state(state_path)
    paused, pause_why = dumptruck_safety.is_automation_paused(base_dir, state)
    cdp_ok, cdp_info = _probe_cdp(port)
    lock_owner = dumptruck_lock.current_lock_owner(base_dir / "data" / "facebook_9227.lock")

    groups = dumptruck_agent.load_groups_csv(base_dir / "facebook_groups.csv")
    rows = dumptruck_agent.load_leads_csv(base_dir / "dumptruck_shortlist.csv")
    counts: dict[str, int] = {}
    for r in rows:
        st = (r.get("Outreach_Status") or "Unknown").strip()
        counts[st] = counts.get(st, 0) + 1

    today = datetime.date.today().isoformat()
    qwen_key, qwen_base = dumptruck_llm.load_qwen_credentials()
    agy_exe = dumptruck_llm.resolve_agy_exe()
    snap = {
        "checked_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "cdp_port": port,
        "cdp_online": cdp_ok,
        "cdp_info": cdp_info,
        "paused": paused,
        "pause_reason": pause_why,
        "lock_owner": lock_owner,
        "qwen_configured": bool(qwen_key),
        "qwen_base_url": qwen_base,
        "agy_exe": agy_exe,
        "groups_total": len(groups),
        "groups_active": sum(1 for g in groups if (g.get("Status") or "Active").lower() == "active"),
        "csv_total": len(rows),
        "csv_counts": counts,
        "engaged_today": dumptruck_state.daily_engage_count(state, today),
        "needs_human_count": len(state.get("needs_human") or []),
        "transcripts_count": len(state.get("transcripts") or []),
    }
    out_path = base_dir / "data" / "watchdog_status.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(snap, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    log_line(
        "WATCHDOG",
        f"cdp_online={cdp_ok} paused={paused} groups={snap['groups_total']} "
        f"pending={counts.get('Pending', 0)} contacted={counts.get('Contacted', 0)} "
        f"quoted={counts.get('Quoted', 0)} needs_human={snap['needs_human_count']}",
        base_dir=base_dir,
    )
    return snap


def maybe_recover_login_cooldown(
    state: dict[str, Any],
    base_dir: Path = BASE_DIR,
    port: int = 9227,
    profile_dir: str = "",
) -> dict[str, Any]:
    if (Path(base_dir) / "data" / "PAUSE_AUTOMATION").exists():
        return state
    reason = str(state.get("pause_reason") or "")
    if not reason.startswith("facebook_login"):
        return state
    cd_active, _ = dumptruck_state.is_cooldown_active(state)
    if not cd_active:
        return state
    cdp_ok, _ = _probe_cdp(port)
    if not cdp_ok:
        return state
    state_path = Path(base_dir) / "data" / "dumptruck_state.json"
    try:
        rc = asyncio.run(
            dumptruck_agent.run_check_login(
                argparse.Namespace(port=port, profile_dir=profile_dir, state_path=str(state_path))
            )
        )
    except Exception:
        rc = 1
    if rc == 0:
        state = dumptruck_state.load_state(state_path)
        log_line("AUTH", f"Facebook login detected on Chrome :{port}; cleared stale cooldown ({reason})", base_dir=base_dir)
    return state


def run_drive(args: argparse.Namespace) -> dict[str, Any]:
    base_dir = Path(getattr(args, "base_dir", BASE_DIR))
    state_path = base_dir / "data" / "dumptruck_state.json"
    lock_path = base_dir / "data" / "facebook_9227.lock"
    groups_csv = base_dir / "facebook_groups.csv"
    groups_txt = base_dir / "groups.txt"
    leads_csv = base_dir / "dumptruck_shortlist.csv"
    status_path = base_dir / "data" / "drive_status.json"

    state = dumptruck_state.load_state(state_path)
    state = maybe_recover_login_cooldown(state, base_dir, int(args.port), getattr(args, "profile_dir", ""))
    paused, why = dumptruck_safety.is_automation_paused(base_dir, state)
    today = datetime.date.today().isoformat()

    snap: dict[str, Any] = {
        "ran_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "send": bool(args.send),
        "skipped": False,
        "groups_discovered": 0,
        "harvested": 0,
        "sent_now": 0,
        "previewed": 0,
        "pending_after": 0,
        "stop": "",
    }

    prot_cd, prot_why = dumptruck_state.is_protected_cooldown_active(state)
    if prot_cd and not getattr(args, "ignore_pause", False):
        snap["skipped"] = True
        snap["stop"] = f"cooldown active: {prot_why}"
        status_path.parent.mkdir(parents=True, exist_ok=True)
        status_path.write_text(json.dumps(snap, indent=2) + "\n", encoding="utf-8")
        log_line("DRIVE", f"Skipped cycle (protected checkpoint lock: {prot_why})", base_dir=base_dir)
        return snap

    if paused and args.send and not getattr(args, "ignore_pause", False):
        snap["skipped"] = True
        snap["stop"] = why
        status_path.parent.mkdir(parents=True, exist_ok=True)
        status_path.write_text(json.dumps(snap, indent=2) + "\n", encoding="utf-8")
        log_line("DRIVE", f"Skipped live cycle ({why})", base_dir=base_dir)
        return snap

    # 1. Discover groups if facebook_groups.csv is empty
    groups = dumptruck_agent.load_groups_csv(groups_csv)
    if not groups:
        log_line("DRIVE", "facebook_groups.csv empty; discovering PH dump truck Facebook groups...", base_dir=base_dir)
        d_args = argparse.Namespace(
            port=args.port,
            profile_dir=getattr(args, "profile_dir", ""),
            groups_csv=str(groups_csv),
            groups_txt=str(groups_txt),
            state_path=str(state_path),
            lock_path=str(lock_path),
            query="",
            max_queries=3,
            scrolls=3,
            no_joined=False,
            seed_only=False,
        )
        added_g, stop_g = asyncio.run(dumptruck_agent.run_discover_groups(d_args))
        snap["groups_discovered"] = added_g
        if stop_g:
            snap["stop"] = stop_g
            status_path.parent.mkdir(parents=True, exist_ok=True)
            status_path.write_text(json.dumps(snap, indent=2) + "\n", encoding="utf-8")
            return snap

    # 2. Top up Pending 18 CBM leads if below min_pending
    leads = dumptruck_agent.load_leads_csv(leads_csv)
    pending_count = sum(1 for r in leads if (r.get("Outreach_Status") or "Pending") == "Pending")
    min_pending = int(getattr(args, "min_pending", 5))
    if pending_count < min_pending:
        kw = next_keyword(state)
        dumptruck_state.save_state(state, state_path)
        log_line("DRIVE", f"Pending ({pending_count}) < {min_pending}; searching '{kw}' across FB groups...", base_dir=base_dir)
        s_args = argparse.Namespace(
            port=args.port,
            profile_dir=getattr(args, "profile_dir", ""),
            groups_csv=str(groups_csv),
            csv=str(leads_csv),
            state_path=str(state_path),
            lock_path=str(lock_path),
            query=kw,
            max_groups=int(getattr(args, "max_groups", 5)),
            scrolls=3,
            groups_only=False,
            backend=getattr(args, "backend", "qwen"),
            no_llm=bool(getattr(args, "no_llm", False)),
            ignore_pause=bool(getattr(args, "ignore_pause", False)),
        )
        added, stop_s = asyncio.run(dumptruck_agent.run_search(s_args))
        snap["harvested"] = len(added)
        if stop_s:
            snap["stop"] = stop_s
            status_path.parent.mkdir(parents=True, exist_ok=True)
            status_path.write_text(json.dumps(snap, indent=2) + "\n", encoding="utf-8")
            return snap

    # 3. Engage capped batch (Comment + Messenger DM)
    daily_cap = int(getattr(args, "daily_cap", 5))
    batch = int(getattr(args, "batch", 2))
    already_today = dumptruck_state.daily_engage_count(state, today)
    remaining_today = max(0, daily_cap - already_today)
    if args.send and remaining_today <= 0:
        snap["stop"] = f"daily_cap ({daily_cap}/day reached)"
        log_line("DRIVE", f"Daily cap reached ({already_today}/{daily_cap}); skipping engage.", base_dir=base_dir)
    else:
        e_limit = min(batch, remaining_today) if args.send else min(batch, 1)
        e_args = argparse.Namespace(
            port=args.port,
            profile_dir=getattr(args, "profile_dir", ""),
            csv=str(leads_csv),
            state_path=str(state_path),
            lock_path=str(lock_path),
            operator="",
            mode=str(getattr(args, "mode", "both")),
            limit=e_limit,
            daily_cap=daily_cap,
            delay=float(getattr(args, "delay", 45.0)),
            backend=getattr(args, "backend", "qwen"),
            no_llm=bool(getattr(args, "no_llm", False)),
            preview_only=False,
            send=bool(args.send),
            yes=True,
            ignore_pause=bool(getattr(args, "ignore_pause", False)),
        )
        eres = asyncio.run(dumptruck_agent.run_engage(e_args))
        snap["sent_now"] = int(eres.get("sent", 0))
        snap["previewed"] = int(eres.get("previewed", 0))
        if eres.get("stop"):
            snap["stop"] = str(eres["stop"])

    leads_after = dumptruck_agent.load_leads_csv(leads_csv)
    snap["pending_after"] = sum(1 for r in leads_after if (r.get("Outreach_Status") or "Pending") == "Pending")
    status_path.parent.mkdir(parents=True, exist_ok=True)
    status_path.write_text(json.dumps(snap, indent=2) + "\n", encoding="utf-8")
    log_line(
        "DRIVE",
        f"Done: harvested={snap['harvested']} sent={snap['sent_now']} previewed={snap['previewed']} "
        f"pending={snap['pending_after']} stop={snap['stop'] or 'ok'}",
        base_dir=base_dir,
    )
    return snap


def cmd_discover(args: argparse.Namespace) -> int:
    log_line("DISCOVER", f"Running Facebook group discovery (max_queries={args.max_queries})")
    added, stop = asyncio.run(dumptruck_agent.run_discover_groups(args))
    log_line("DISCOVER", f"Done: added={added} stop={stop or 'ok'}")
    return 0


def cmd_harvest(args: argparse.Namespace) -> int:
    state = dumptruck_state.load_state()
    kw = args.query or next_keyword(state)
    dumptruck_state.save_state(state)
    args.query = kw
    log_line("HARVEST", f"Scanning FB groups + global posts for '{kw}' (max_groups={args.max_groups})")
    added, stop = asyncio.run(dumptruck_agent.run_search(args))
    log_line("HARVEST", f"Done: added={len(added)} stop={stop or 'ok'}")
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    state = dumptruck_state.load_state()
    state = maybe_recover_login_cooldown(state, BASE_DIR, int(args.port), getattr(args, "profile_dir", ""))
    prot_cd, prot_why = dumptruck_state.is_protected_cooldown_active(state)
    if prot_cd and not getattr(args, "ignore_pause", False):
        log_line("WATCH", f"Skipped watch (protected checkpoint lock: {prot_why})")
        return 0
    paused, why = dumptruck_safety.is_automation_paused(BASE_DIR, state)
    if paused and args.send and not getattr(args, "ignore_pause", False):
        log_line("WATCH", f"Skipped live watch (paused: {why})")
        return 0
    log_line("WATCH", f"Scanning Facebook Messenger inbox (limit={args.limit}, send={args.send})")
    res = asyncio.run(dumptruck_agent.run_inbox(args))
    log_line("WATCH", f"Finished: {res}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Dump Truck Agent background job runner")
    p.add_argument("--port", type=int, default=dumptruck_agent.DEFAULT_PORT)
    p.add_argument("--profile-dir", default="")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("watchdog", help="Write health snapshot to data/watchdog_status.json")

    p_disc = sub.add_parser("discover", help="Discover PH dump truck Facebook groups")
    p_disc.add_argument("--query", default="")
    p_disc.add_argument("--max-queries", type=int, default=4)
    p_disc.add_argument("--scrolls", type=int, default=3)
    p_disc.add_argument("--no-joined", action="store_true")
    p_disc.add_argument("--seed-only", action="store_true")

    p_harv = sub.add_parser("harvest", help="Rotate query and harvest 18 CBM posts across groups")
    p_harv.add_argument("--query", default="")
    p_harv.add_argument("--max-groups", type=int, default=5)
    p_harv.add_argument("--scrolls", type=int, default=3)
    p_harv.add_argument("--groups-only", action="store_true")
    p_harv.add_argument("--backend", default="qwen")
    p_harv.add_argument("--no-llm", action="store_true")
    p_harv.add_argument("--ignore-pause", action="store_true")

    p_watch = sub.add_parser("watch", help="Watch Facebook Messenger inbox for rental replies")
    p_watch.add_argument("--limit", type=int, default=15)
    p_watch.add_argument("--max-replies", type=int, default=6)
    p_watch.add_argument("--backend", default="qwen")
    p_watch.add_argument("--no-llm", action="store_true")
    p_watch.add_argument("--send", action="store_true")
    p_watch.add_argument("--ignore-pause", action="store_true")

    p_drive = sub.add_parser("drive", help="Autopilot cycle: discover -> search top-up -> comment & DM")
    p_drive.add_argument("--send", action="store_true")
    p_drive.add_argument("--min-pending", type=int, default=5)
    p_drive.add_argument("--batch", type=int, default=2)
    p_drive.add_argument("--daily-cap", type=int, default=5)
    p_drive.add_argument("--delay", type=float, default=45.0)
    p_drive.add_argument("--max-groups", type=int, default=5)
    p_drive.add_argument("--mode", choices=["both", "comment", "dm"], default="both")
    p_drive.add_argument("--backend", default="qwen")
    p_drive.add_argument("--no-llm", action="store_true")
    p_drive.add_argument("--ignore-pause", action="store_true")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.cmd == "watchdog":
        run_watchdog(BASE_DIR, port=int(args.port))
        return 0
    if args.cmd == "discover":
        return cmd_discover(args)
    if args.cmd == "harvest":
        return cmd_harvest(args)
    if args.cmd == "watch":
        return cmd_watch(args)
    if args.cmd == "drive":
        run_drive(args)
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
