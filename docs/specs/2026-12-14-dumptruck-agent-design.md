# Dump Truck Agent Design — Facebook Groups & Messenger 18 CBM Rental Sourcing (Hermes `dump-truck-agent`)

**Date:** 2026-12-14  
**Workspace:** `C:\Users\User\Desktop\Dump Truck Agent`  
**Hermes Profile:** `dump-truck-agent` (`qwen3.8-flash` via `alibaba-token-plan` / `DASHSCOPE_API_KEY`, fallback `agy.EXE`)  
**Dedicated Chrome CDP:** `127.0.0.1:9227` (`%LOCALAPPDATA%\hermes\cache\chrome-dumptruck-fb-profile`)  
**Optional Proxy Bridge:** `127.0.0.1:9228`  
**Local Operations Dashboard:** `http://127.0.0.1:8789`

---

## 1. Intent & Why

Automate end-to-end **18 CBM ("18bm") dump truck rental sourcing across Facebook Groups and Facebook Messenger** inside **Hermes Agent (`dump-truck-agent` profile)**, modeled on the proven `Warehouse Agent` architecture — with strict single-instance CDP locking, anti-double-send claims, anti-spam template rotation, checkpoint/login cooldown protection, a clean CSV comparison sheet, a local operations dashboard, and daily Hermes learning.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
1. **All-Groups Discovery (`discover-groups` + `facebook_groups.csv`):**
   - Auto-discover PH dump truck & heavy equipment rental Facebook Groups via Facebook Group Search (`facebook.com/search/groups/?q=...`) + the logged-in account's Joined Groups (`facebook.com/groups/joins/`) + user-editable `groups.txt`.
   - Store deduplicated groups in `facebook_groups.csv` with scan timestamps and hit counts.
2. **18 CBM Dump Truck Post Search & Qualification (`search` + `dumptruck_shortlist.csv`):**
   - Crawl BOTH global Facebook Group post search AND individual groups from `facebook_groups.csv` (group-internal search + recent feed).
   - Strictly qualify posts offering **18 CBM / 18bm / 18 cubic meter** (10W / 12W) dump trucks **FOR RENT** via deterministic heuristic screening (`dumptruck_safety.py`) + Qwen structured extraction (`dumptruck_llm.py`).
   - Reject "for sale only", "looking for / LF" (other renters), tiny 4W/6W trucks without 18 CBM, parts/tires, and driver-wanted ads.
3. **Facebook Communication (`engage` + `inbox` + `reply`):**
   - **Stage 1 Outreach (`engage`):** Comment under the matching Facebook Group post AND send a Facebook Messenger DM (supports `--mode both|comment|dm`), rotating across 4 natural Taglish/English variants in `inquiry_template.txt` with randomized human-like pacing. Dry-run by default; live requires `--send --yes`.
   - **Messenger Negotiation (`inbox`):** Stay strictly on `facebook.com/messages/t/` (never navigate to `messenger.com`), check Inbox + Message Requests (`You may know` / `Spam`), dismiss scam-warning modals, identify threads by numeric `/t/(\d+)` ID, strictly enforce CSV lead allowlist (never touch personal/unrelated chats), extract PHP rental quotes (daily/monthly/per-trip/per-CBM, driver & diesel inclusion, unit count, garage location, availability, contact) into `dumptruck_shortlist.csv`, and send concise Taglish follow-ups for missing fields only.
4. **Editable Buyer Specs (`rental_spec.txt`, `inquiry_template.txt`, `groups.txt`):**
   - Non-code plain text files so the user can update site location, unit counts, duration, or target groups anytime without touching Python.
5. **Hermes Integration + Local Dashboard + Safety:**
   - Dedicated Hermes profile `dump-truck-agent`, skill `dumptruck-sourcing`, `AGENTS.md`, `RUNBOOK.md`, `open_hermes.bat`, `open_dashboard.bat`, `run_automation.bat`, `setup_dumptruck_crons.ps1`, `remove_dumptruck_crons.ps1`.
   - Local loopback-only Operations Dashboard (`http://127.0.0.1:8789`) displaying Chrome `:9227` health, Hermes cron timeline, Facebook Group directory, 18 CBM rental leads table with rate comparison, Attention Queue (`needs_human`), Playbook rule approval, and Live Logs.

### Non-Goals
- Bypassing Facebook login, 2FA, CAPTCHA, or account checkpoints (always hard-stop + 24h checkpoint cooldown or 60m login cooldown).
- Auto-joining private groups that require answering membership questions automatically (flagged in `facebook_groups.csv` for manual join if private).
- Auto-posting "Looking For" ads to groups (out of scope per user preference; outreach is Comment + Messenger DM on existing rental posts).
- Touching `Warehouse Agent` (`:9225`, `:8787`), `FreightAgent` (`:9223`, `:8000`), or any other Hermes profile.

### Anti-Goals (Failure Even If Technically Working)
- Messaging personal/family/unrelated Facebook chats (must match active `dumptruck_shortlist.csv` allowlist by thread ID or verified lead).
- Sending identical copy-paste spam comments/DMs or double-commenting/double-DMing the same post or operator (must claim post/thread in `data/dumptruck_state.json` BEFORE sending).
- Continuing to automate after a Facebook checkpoint, restriction popup, or "temporarily blocked" warning (must immediately set 24h `facebook_checkpoint` lock requiring `--force` to clear).
- Inventing project site/budget facts not present in `rental_spec.txt`.

---

## 3. Hard Constraints & Isolation

1. **Port & Profile Fence:** Chrome CDP `9227`, Proxy Bridge `9228`, Local UI `8789`, Hermes profile `dump-truck-agent`, Workspace `C:\Users\User\Desktop\Dump Truck Agent`. Zero collision with Warehouse (`9225`/`9226`/`8787`) or Freight (`9223`/`8000`).
2. **Facebook-Only URL Enforcement:** `is_allowed_facebook_url()` permits only `https://*.facebook.com` (and `fb.com` group/post links normalized to `www.facebook.com`); blocks `messenger.com` direct nav, `wa.me`, `t.me`, external spam URLs.
3. **PID Lock:** Atomic `O_CREAT | O_EXCL` lock at `data/facebook_9227.lock` prevents concurrent crons from colliding on Chrome `:9227`.
4. **Kill Switch & Safe Initial State:** Presence of `data/PAUSE_AUTOMATION` immediately blocks all live `--send` actions (comments, DMs, inbox replies) while keeping read-only status, watchdog, and discovery/dry-runs operational. Initial setup places `data/PAUSE_AUTOMATION` until the user logs into Facebook on Chrome `:9227` and clicks Resume.
5. **Warm-Up Caps:** Default `--daily-cap 5` new engagements/day, `--batch 2` per autopilot cycle, max 3 replies/lead/day, max 6 inbox replies/watch cycle, randomized 45–90s pacing on live sends.

---

## 4. Module Architecture

```text
Dump Truck Agent/
├── .venv/                       # Dedicated Python 3.12 venv (websockets, pytest)
├── dumptruck_lock.py            # PID-verified CDP :9227 lock (data/facebook_9227.lock)
├── dumptruck_state.py           # Atomic JSON state (claimed posts/threads, hashes, daily caps, needs_human, transcripts, cooldowns)
├── dumptruck_proxy.py           # Optional loopback HTTP/CONNECT proxy bridge (127.0.0.1:9228)
├── dumptruck_safety.py          # 18 CBM post qualifier, FB URL allowlist, outbound validator, checkpoint/bot/ack detectors, playbook I/O
├── dumptruck_llm.py             # Dual-backend LLM (Qwen 3.8 Flash primary + agy.EXE fallback): post qualification, PHP quote extraction, Taglish drafting
├── dumptruck_agent.py           # Main Chrome CDP :9227 CLI: launch, status, check-login, discover-groups, search, engage, inbox, reply, auto
├── dumptruck_jobs.py            # Background cron runner: discover, harvest, engage, watch, drive, watchdog
├── dumptruck_ui.py              # Loopback-only Operations Dashboard server (127.0.0.1:8789)
├── ui/                          # Dashboard frontend (index.html, styles.css, app.js)
├── rental_spec.txt              # Editable 18 CBM rental requirements
├── inquiry_template.txt         # Editable 4-variant rotated Taglish/English comment & DM templates
├── groups.txt                   # Editable seed FB group URLs & discovery queries
├── facebook_groups.csv          # Discovered & curated FB Groups directory
├── dumptruck_shortlist.csv      # 18 CBM dump truck rental leads & rate comparison tracker
├── docs/learned_playbook.md     # Approved Rules & Pending Human Review
├── hermes_skill/dumptruck-sourcing/SKILL.md
├── AGENTS.md / README.md / RUNBOOK.md
├── run_agent.bat / run_agent.sh / run_automation.bat / open_hermes.bat / open_dashboard.bat / setup_new_pc.bat
├── setup_dumptruck_crons.ps1 / remove_dumptruck_crons.ps1
└── tests/                       # Full pytest suite (TDD)
```
