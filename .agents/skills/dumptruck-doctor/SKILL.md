---
name: dumptruck-doctor
description: Diagnose Dump Truck Agent live runs, Chrome :9227 health, Flight Recorder failure screenshots, Messenger recipient safety locks, Obsidian Qwen outreach quality, stale claims, and Railway Control Tower sync. Use whenever the user asks to diagnose, debug, audit, or check why Dump Truck Agent failed or isn't getting replies.
---

# Dump Truck Doctor — 6-Point Diagnostic Audit

Run this deterministic audit whenever the user asks to diagnose, troubleshoot, or inspect the Dump Truck Agent (`C:\Users\User\Desktop\Dump Truck Agent`).

## Diagnostic Checklist (Execute in Order)

1. **Chrome `:9227` & Facebook Session Health**
   - Run `.\.venv\Scripts\python.exe dumptruck_agent.py check-login`
   - Check `http://127.0.0.1:8789/api/state` (or `data/watchdog_status.json` if dashboard is stopped) for `cdp_online`, `paused`, `cooldown_active`, `engaged_today / daily_cap`, and `lock_owner`.

2. **Flight Recorder Screenshots & Error Trace (`data/debug_shots/`)**
   - Read the last 10 lines of `data/debug_shots/flight_recorder.jsonl`.
   - For the 1–3 most recent failure entries with a `.png` file, **open the PNG using `read_file`** so you visually inspect the exact Chrome screen at the moment of failure (`recipient_mismatch`, `facebook_checkpoint`, `message_button_not_found`, `comment_box_not_found`).

3. **Live Automation Log (`data/dumptruck_live.log`)**
   - Tail the last 50 lines of `data/dumptruck_live.log`.
   - Flag `[Safety Lock]`, `checkpoint`, `login_required`, `Restricted`, `Failed`, `Skipped`, or unhandled tracebacks.

4. **State & Stale Claim Audit (`data/dumptruck_state.json` vs `dumptruck_shortlist.csv`)**
   - Compare `claimed_posts` in `data/dumptruck_state.json` against `Pending` rows in `dumptruck_shortlist.csv` to spot orphaned claims preventing pending leads from being contacted.
   - Inspect `recent_comments` and `recent_dms` against `docs/Qwen Outreach Instructions.md` to confirm messages are natural, non-repetitive, and do NOT prematurely drop lowball price caps on the first cold DM.

5. **Shortlist & Group Hygiene (`dumptruck_shortlist.csv`, `facebook_groups.csv`)**
   - Check for missing `Messenger_Thread_ID` on `Contacted` rows, missing `[via <account>]` tags, off-topic/driver-only groups, or duplicate phone numbers.

6. **Railway Control Tower Sync Health (if `DUMPTRUCK_HUB_URL` is configured in `.env`)**
   - Check if `DUMPTRUCK_HUB_URL` is set (NEVER print tokens or API keys!).
   - Probe `<DUMPTRUCK_HUB_URL>/health` and verify recent heartbeats & failure events.

## Output Format
Present a concise Taglish report with:
- **Overall Health:** Green / Warning / Blocked
- **Root Causes Found:** exact file/screenshot evidence
- **Immediate Fixes:** actionable 1-click actions or exact code/config patches ready to apply
