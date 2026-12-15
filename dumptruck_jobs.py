#!/usr/bin/env python3
"""Background job entrypoints for Dump Truck Agent Hermes crons."""
from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import random
import time
import urllib.request
from pathlib import Path
from typing import Any

import dumptruck_agent
import dumptruck_hub_client
import dumptruck_llm
import dumptruck_lock
import dumptruck_paths
import dumptruck_safety
import dumptruck_state

BASE_DIR = dumptruck_paths.get_app_dir()
MANILA_TZ = datetime.timezone(datetime.timedelta(hours=8))

SEARCH_KEYWORDS = list(dumptruck_agent.DEFAULT_SEARCH_QUERIES)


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


_REMOTE_PAUSE_MARKER = "Remote pause from Railway Hub"


def _read_log_tail(base_dir: Path, lines: int = 30) -> str:
    log_path = Path(base_dir) / "data" / "dumptruck_live.log"
    if not log_path.exists():
        return ""
    try:
        all_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(all_lines[-lines:])
    except OSError:
        return ""


def _read_loop_phase(base_dir: Path) -> str:
    p = Path(base_dir) / "data" / "loop_status.json"
    if not p.exists():
        return "idle"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return str(data.get("phase") or "idle")
    except Exception:
        return "idle"


def _apply_remote_pause(base_dir: Path, remote_pause: bool) -> None:
    pause_file = Path(base_dir) / "data" / "PAUSE_AUTOMATION"
    if remote_pause:
        if not pause_file.exists():
            pause_file.parent.mkdir(parents=True, exist_ok=True)
            pause_file.write_text(_REMOTE_PAUSE_MARKER + "\n", encoding="utf-8")
            log_line("HUB", "Remote PAUSE received from Railway Control Tower.", base_dir=base_dir)
    else:
        if pause_file.exists():
            try:
                content = pause_file.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                content = ""
            if content == _REMOTE_PAUSE_MARKER:
                try:
                    pause_file.unlink()
                    log_line("HUB", "Remote RESUME received from Railway Control Tower.", base_dir=base_dir)
                except OSError:
                    pass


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

    # Push live PC heartbeat + log tail to Railway Hub (no-op if unconfigured)
    daily_cap = dumptruck_agent.resolve_daily_cap(base_dir=base_dir)
    last_err = ""
    if not cdp_ok:
        last_err = f"Chrome :{port} offline ({cdp_info[:140]})"
    elif paused and pause_why and "pause file" not in pause_why.lower():
        last_err = pause_why
    hb = dumptruck_hub_client.push_heartbeat(
        phase=_read_loop_phase(base_dir),
        cdp_online=cdp_ok,
        paused=paused,
        engaged_today=snap["engaged_today"],
        daily_cap=daily_cap,
        leads_total=snap["csv_total"],
        groups_total=snap["groups_total"],
        last_error=last_err,
        last_log_tail=_read_log_tail(base_dir, lines=30),
        clear_error=(cdp_ok and not last_err),
        base_dir=base_dir,
    )
    if isinstance(hb, dict) and "remote_pause" in hb:
        _apply_remote_pause(base_dir, bool(hb["remote_pause"]))
        snap["remote_pause"] = bool(hb["remote_pause"])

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

    # 2. Top up Pending 18 CBM leads if below min_pending (or always when --always-harvest is active)
    leads = dumptruck_agent.load_leads_csv(leads_csv)
    pending_count = sum(1 for r in leads if (r.get("Outreach_Status") or "Pending") == "Pending")
    min_pending = int(getattr(args, "min_pending", 5))
    always_harvest = bool(getattr(args, "always_harvest", False))
    if always_harvest or pending_count < min_pending:
        kw = next_keyword(state)
        dumptruck_state.save_state(state, state_path)
        log_line("DRIVE", f"Pending ({pending_count}) / target {min_pending}; searching '{kw}' across FB groups, pages & marketplace...", base_dir=base_dir)
        s_args = argparse.Namespace(
            port=args.port,
            profile_dir=getattr(args, "profile_dir", ""),
            groups_csv=str(groups_csv),
            csv=str(leads_csv),
            state_path=str(state_path),
            lock_path=str(lock_path),
            query=kw,
            max_groups=int(getattr(args, "max_groups", 5)),
            scrolls=int(getattr(args, "scrolls", 3)),
            groups_only=False,
            no_pages=bool(getattr(args, "no_pages", False)),
            no_marketplace=bool(getattr(args, "no_marketplace", False)),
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

    # 3. Engage capped or unlimited batch (Comment + Messenger DM; daily_cap <= 0 means unlimited!)
    raw_cap = getattr(args, "daily_cap", None)
    daily_cap = dumptruck_agent.resolve_daily_cap(raw_cap, base_dir=base_dir)
    batch = int(getattr(args, "batch", 2))
    already_today = dumptruck_state.daily_engage_count(state, today)
    unlimited = daily_cap <= 0
    remaining_today = batch if unlimited else max(0, daily_cap - already_today)
    if args.send and (not unlimited) and remaining_today <= 0:
        snap["stop"] = f"daily_cap ({daily_cap}/day reached)"
        log_line("DRIVE", f"Daily cold-DM cap reached ({already_today}/{daily_cap}); search & inbox replies stay unlimited.", base_dir=base_dir)
    else:
        e_limit = (batch if unlimited else min(batch, remaining_today)) if args.send else min(batch, 1)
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
            delay=float(getattr(args, "delay", dumptruck_agent.resolve_send_delay(base_dir=base_dir))),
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


def is_within_active_hours(now: datetime.datetime | None = None, base_dir: Path = BASE_DIR) -> bool:
    start_h, end_h = dumptruck_agent.resolve_active_hours(base_dir=base_dir)
    if start_h == 0 and end_h == 24:
        return True
    cur = (now or datetime.datetime.now(MANILA_TZ)).astimezone(MANILA_TZ)
    return start_h <= cur.hour < end_h


def _write_loop_status(base_dir: Path, payload: dict[str, Any]) -> None:
    p = Path(base_dir) / "data" / "loop_status.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError:
        pass


def _sleep_interruptible(seconds: float, base_dir: Path) -> bool:
    """Sleep in 3s slices; return False early if PAUSE_AUTOMATION appears."""
    deadline = time.time() + max(0.0, seconds)
    while time.time() < deadline:
        if (Path(base_dir) / "data" / "PAUSE_AUTOMATION").exists():
            return False
        time.sleep(min(3.0, max(0.1, deadline - time.time())))
    return True


def run_loop(args: argparse.Namespace) -> dict[str, Any]:
    """Safe High-Volume continuous pipeline: unlimited Search + paced cold DMs + unlimited Inbox replies."""
    base_dir = Path(getattr(args, "base_dir", BASE_DIR))
    state_path = base_dir / "data" / "dumptruck_state.json"
    daily_cap = dumptruck_agent.resolve_daily_cap(getattr(args, "daily_cap", None), base_dir=base_dir)
    delay = dumptruck_agent.resolve_send_delay(getattr(args, "delay", None), base_dir=base_dir)
    rest_sec = max(15.0, float(getattr(args, "rest", 90.0)))
    batch = max(1, int(getattr(args, "batch", 2)))
    break_every = max(1, int(getattr(args, "break_every", 4)))
    break_sec = max(60.0, float(getattr(args, "break_sec", 720.0)))  # 12 min human break every 4-5 DMs
    inbox_every = max(1, int(getattr(args, "inbox_every", 2)))
    max_cycles = int(getattr(args, "max_cycles", 0))

    summary = {"cycles": 0, "harvested": 0, "sent": 0, "replied": 0, "stop": ""}
    sent_since_break = 0
    log_line(
        "LOOP",
        f"Starting Safe High-Volume continuous loop (daily_cap={daily_cap or 'unlimited'}, delay={delay:.0f}s, "
        f"break={break_sec/60:.0f}m/{break_every} DMs, rest={rest_sec:.0f}s, send={bool(args.send)})",
        base_dir=base_dir,
    )

    try:
        while max_cycles <= 0 or summary["cycles"] < max_cycles:
            summary["cycles"] += 1
            cyc = summary["cycles"]
            state = dumptruck_state.load_state(state_path)
            prot_cd, prot_why = dumptruck_state.is_protected_cooldown_active(state)
            if prot_cd:
                summary["stop"] = f"cooldown active: {prot_why}"
                _write_loop_status(base_dir, {"phase": "checkpoint_stopped", "cycle": cyc, **summary, "updated_at": datetime.datetime.now(MANILA_TZ).isoformat(timespec="seconds")})
                log_line("LOOP", f"Stopping continuous loop ({summary['stop']})", base_dir=base_dir)
                break

            paused, pause_why = dumptruck_safety.is_automation_paused(base_dir, state)
            if paused and args.send:
                _write_loop_status(base_dir, {"phase": "paused", "cycle": cyc, "detail": pause_why, **summary, "updated_at": datetime.datetime.now(MANILA_TZ).isoformat(timespec="seconds")})
                log_line("LOOP", f"Paused ({pause_why}); checking again in 30s...", base_dir=base_dir)
                if max_cycles > 0:
                    summary["stop"] = pause_why
                    break
                time.sleep(30.0)
                continue

            if args.send and not is_within_active_hours(base_dir=base_dir):
                start_h, end_h = dumptruck_agent.resolve_active_hours(base_dir=base_dir)
                _write_loop_status(base_dir, {"phase": "outside_hours", "cycle": cyc, "detail": f"Active {start_h:02d}:00-{end_h:02d}:00 Manila", **summary, "updated_at": datetime.datetime.now(MANILA_TZ).isoformat(timespec="seconds")})
                if max_cycles > 0:
                    summary["stop"] = "outside_active_hours"
                    break
                _sleep_interruptible(60.0, base_dir)
                continue

            # Step 1 & 2: Harvest fresh leads + send up to `batch` paced cold DMs (if under daily_cap or unlimited)
            _write_loop_status(base_dir, {"phase": "searching_and_messaging", "cycle": cyc, **summary, "updated_at": datetime.datetime.now(MANILA_TZ).isoformat(timespec="seconds")})
            d_args = argparse.Namespace(
                port=args.port,
                profile_dir=getattr(args, "profile_dir", ""),
                base_dir=str(base_dir),
                send=bool(args.send),
                min_pending=int(getattr(args, "min_pending", 5)),
                always_harvest=True,
                batch=batch,
                daily_cap=daily_cap,
                delay=delay,
                max_groups=int(getattr(args, "max_groups", 3)),
                scrolls=int(getattr(args, "scrolls", 3)),
                mode=str(getattr(args, "mode", "both")),
                backend=getattr(args, "backend", "qwen"),
                no_llm=bool(getattr(args, "no_llm", False)),
                no_pages=bool(getattr(args, "no_pages", False)),
                no_marketplace=bool(getattr(args, "no_marketplace", False)),
                ignore_pause=False,
            )
            snap = run_drive(d_args)
            summary["harvested"] += int(snap.get("harvested", 0))
            sent_now = int(snap.get("sent_now", 0))
            summary["sent"] += sent_now
            sent_since_break += sent_now
            if snap.get("stop") and ("checkpoint" in str(snap["stop"]).lower() or "login" in str(snap["stop"]).lower()):
                summary["stop"] = str(snap["stop"])
                _write_loop_status(base_dir, {"phase": "stopped", "cycle": cyc, **summary, "updated_at": datetime.datetime.now(MANILA_TZ).isoformat(timespec="seconds")})
                break

            # Step 3: Interleaved Unlimited Messenger Inbox Watch (replies & <=15k negotiation!)
            if cyc % inbox_every == 0:
                _write_loop_status(base_dir, {"phase": "watching_inbox", "cycle": cyc, **summary, "updated_at": datetime.datetime.now(MANILA_TZ).isoformat(timespec="seconds")})
                w_args = argparse.Namespace(
                    port=args.port,
                    profile_dir=getattr(args, "profile_dir", ""),
                    limit=15,
                    max_replies=8,
                    backend=getattr(args, "backend", "qwen"),
                    no_llm=bool(getattr(args, "no_llm", False)),
                    send=bool(args.send),
                    ignore_pause=False,
                )
                ires = asyncio.run(dumptruck_agent.run_inbox(w_args))
                summary["replied"] += int(ires.get("replied", 0)) if isinstance(ires, dict) else 0

            run_watchdog(base_dir=base_dir, port=int(args.port))
            if max_cycles > 0 and summary["cycles"] >= max_cycles:
                break

            # Step 4: Human-like cooldown break every 4–5 cold DMs, otherwise short rest
            if sent_since_break >= break_every and args.send:
                sent_since_break = 0
                jitter_break = break_sec * random.uniform(0.85, 1.2)
                log_line("LOOP", f"Taking human pacing break ({jitter_break/60:.1f}m after {break_every} cold DMs)...", base_dir=base_dir)
                _write_loop_status(base_dir, {"phase": "human_break", "cycle": cyc, "detail": f"Break ~{int(jitter_break/60)}m", **summary, "updated_at": datetime.datetime.now(MANILA_TZ).isoformat(timespec="seconds")})
                _sleep_interruptible(jitter_break, base_dir)
            else:
                _write_loop_status(base_dir, {"phase": "resting", "cycle": cyc, "detail": f"Next cycle in ~{int(rest_sec)}s", **summary, "updated_at": datetime.datetime.now(MANILA_TZ).isoformat(timespec="seconds")})
                _sleep_interruptible(rest_sec, base_dir)
    except KeyboardInterrupt:
        summary["stop"] = "interrupted"
        log_line("LOOP", "Continuous loop stopped by user.", base_dir=base_dir)
    except Exception as exc:
        summary["stop"] = f"error: {exc}"
        log_line("LOOP", f"Continuous loop error: {exc}", base_dir=base_dir)
        dumptruck_hub_client.report_event(
            level="error",
            step="loop",
            error_code="loop_exception",
            message=str(exc),
            base_dir=base_dir,
        )
    return summary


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
    p_drive.add_argument("--always-harvest", action="store_true")
    p_drive.add_argument("--batch", type=int, default=2)
    p_drive.add_argument("--daily-cap", type=int, default=None, help="Daily cold-DM cap (0=unlimited, default from .env/20)")
    p_drive.add_argument("--delay", type=float, default=dumptruck_agent.resolve_send_delay())
    p_drive.add_argument("--max-groups", type=int, default=5)
    p_drive.add_argument("--scrolls", type=int, default=3)
    p_drive.add_argument("--mode", choices=["both", "comment", "dm"], default="both")
    p_drive.add_argument("--no-pages", action="store_true")
    p_drive.add_argument("--no-marketplace", action="store_true")
    p_drive.add_argument("--backend", default="qwen")
    p_drive.add_argument("--no-llm", action="store_true")
    p_drive.add_argument("--ignore-pause", action="store_true")

    p_loop = sub.add_parser("loop", help="Continuous Safe High-Volume loop: unlimited search + paced cold DMs + unlimited replies")
    p_loop.add_argument("--send", action="store_true")
    p_loop.add_argument("--min-pending", type=int, default=5)
    p_loop.add_argument("--batch", type=int, default=2)
    p_loop.add_argument("--daily-cap", type=int, default=None, help="0=unlimited, default 20/day Safe High-Volume")
    p_loop.add_argument("--delay", type=float, default=None, help="Seconds between DMs (default ~115s jitter)")
    p_loop.add_argument("--rest", type=float, default=90.0, help="Seconds between continuous cycles")
    p_loop.add_argument("--break-every", type=int, default=4, help="Take a human break after N cold DMs")
    p_loop.add_argument("--break-sec", type=float, default=720.0, help="Break length in seconds (default 12m)")
    p_loop.add_argument("--inbox-every", type=int, default=2, help="Check Messenger inbox every N cycles")
    p_loop.add_argument("--max-groups", type=int, default=3)
    p_loop.add_argument("--scrolls", type=int, default=3)
    p_loop.add_argument("--max-cycles", type=int, default=0, help="0=run forever")
    p_loop.add_argument("--mode", choices=["both", "comment", "dm"], default="both")
    p_loop.add_argument("--no-pages", action="store_true")
    p_loop.add_argument("--no-marketplace", action="store_true")
    p_loop.add_argument("--backend", default="qwen")
    p_loop.add_argument("--no-llm", action="store_true")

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
    if args.cmd == "loop":
        run_loop(args)
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
