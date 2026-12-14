# Dump Truck Agent — >=18 CBM 10-Wheeler Dump Truck (No Wing Type, <= ₱15,000) Facebook Automation

Autonomous **10-wheeler standard dump truck (HINDI wing type), 18 CBM pataas (`>= 18 CBM`; mas okay kung mas malaki sa 18 CBM at `<= ₱15,000`)** discovery, Facebook Group commenting, and Facebook Messenger quote negotiation running on your **Hermes `dump-truck-agent` profile (`qwen3.8-flash`)**, connected to a dedicated logged-in Chrome (`port 9227`, isolated from main Chrome, Warehouse `:9225`, and Freight `:9223`) with a local operations dashboard (`http://127.0.0.1:8789`).

## Quick Start (3 Steps)
1. **Customize your project details (optional, editable anytime):**
   - Edit `rental_spec.txt` (location/site, units needed, duration, dry/wet lease).
   - Edit `groups.txt` if you want to pin specific Facebook Group URLs (the agent also auto-discovers groups via Facebook Search + Joined Groups).
   - Edit `inquiry_template.txt` to customize the 4 rotated Taglish comment & DM templates.
2. **Launch dedicated Chrome `:9227` and sign in to Facebook once:**
   - Double-click `open_hermes.bat` (launches Chrome `:9227` + starts interactive Hermes chat `hermes -p dump-truck-agent`), OR
   - Double-click `open_dashboard.bat` (opens `http://127.0.0.1:8789`), OR
   - Double-click `run_automation.bat` (interactive menu).
3. **Unpause live sends when ready:**
   - Initial setup places `data/PAUSE_AUTOMATION` as a safety lock so zero live comments/DMs are posted before you log in to Facebook.
   - Click **Resume Sends** in the dashboard (`http://127.0.0.1:8789`) or run `.\run_automation.bat resume`.

## Key Files
- `dumptruck_agent.py` — Main Chrome CDP `:9227` CLI (`launch`, `status`, `check-login`, `discover-groups`, `search`, `engage`, `inbox`, `reply`, `auto`).
- `dumptruck_jobs.py` — Scheduled background runner (`discover`, `harvest`, `watch`, `drive`, `watchdog`).
- `dumptruck_ui.py` + `ui/` — Local operations dashboard server (`http://127.0.0.1:8789`).
- `dumptruck_safety.py` — 18 CBM rental qualifier, Facebook URL allowlist, checkpoint/login stop gates, outbound reply validator, playbook I/O.
- `dumptruck_llm.py` — Dual-backend LLM (`qwen3.8-flash` primary + `agy.EXE` fallback), PHP rental quote extractor, Taglish drafter.
- `dumptruck_lock.py` / `dumptruck_state.py` / `dumptruck_proxy.py` — PID lock (`data/facebook_9227.lock`), atomic JSON state, optional loopback proxy bridge (`:9228`).
- `facebook_groups.csv` — All discovered, joined, and curated PH dump truck Facebook groups.
- `dumptruck_shortlist.csv` — Master 18 CBM dump truck rental pipeline & PHP rate comparison sheet.
- `setup_dumptruck_crons.ps1` / `remove_dumptruck_crons.ps1` — Registers/removes Hermes crons on `dump-truck-agent`.

## PowerShell Cheat Sheet

```powershell
# Check Chrome :9227 + groups + 18 CBM leads
.\run_agent.bat status

# Launch dedicated Facebook Chrome (:9227)
.\run_agent.bat launch

# Discover ALL PH dump truck Facebook groups (Search + Joined + groups.txt)
.\run_agent.bat discover-groups --max-queries 5 --scrolls 3

# Search ALL groups + global posts for 18 CBM dump trucks for rent
.\run_agent.bat search --query "18 cbm dump truck for rent" --max-groups 5 --scrolls 3

# Dry-run Comment + Messenger DM (NO send)
.\run_agent.bat engage --mode both --limit 1

# Live Comment + Messenger DM (max 2 per batch, 5/day warm-up cap)
.\run_agent.bat engage --mode both --limit 2 --daily-cap 5 --delay 45 --send --yes

# Watch Messenger inbox & extract PHP rates (add --send for live follow-ups)
.\run_agent.bat inbox --limit 15

# Register / remove Hermes background crons
powershell -ExecutionPolicy Bypass -File .\setup_dumptruck_crons.ps1
powershell -ExecutionPolicy Bypass -File .\remove_dumptruck_crons.ps1
```
