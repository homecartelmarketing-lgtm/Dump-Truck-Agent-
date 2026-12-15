# Plan — Safe High-Volume Continuous Loop + Broad Multi-Source Search (`Dump Truck Agent`)

**Status:** Approved & Executing (`2026-12-15`)

## Approved Architecture (Option 1 — Safe High-Volume + Broad Search)
- **Continuous Unlimited Search / Harvesting:** Keeps discovering and scanning PH Facebook sources continuously without any daily lead cap (still strictly `10W/12W >= 18 CBM` standard dump trucks, **NO wing type**, target **`<= ₱15,000`**).
- **Safe High-Volume Cold DMs:** Default **`20 cold DMs/day`** (`DUMPTRUCK_DAILY_CAP=20`, configurable to `0` for unlimited anytime in `.env`), active window **`8:00 AM – 9:00 PM` Manila time** (`DUMPTRUCK_ACTIVE_HOURS=8-21`), **`90–150s` random human delay** per message, plus automatic **10–15 min cooldown break** every 4–5 cold DMs.
- **Unlimited Continuous Conversations (Replies & Negotiation):** Every ~2 cycles (or every ~10–15 mins), automatically checks Facebook Messenger inbox, extracts PHP rates / driver / diesel, replies to questions, and negotiates `> ₱15,000` quotes down toward `<= ₱15,000` — **NOT counted against the 20/day cold DM cap**.
- **Broad Multi-Source Search (4 Facebook Channels):**
  1. **25+ Rotated PH Taglish, Brand & Regional Global Post Queries** (`pa rent dump truck`, `pa arkila dump truck`, `sinotruk`, `faw`, `isuzu giga`, `hino 10 wheeler`, `bulacan`, `pampanga`, `cavite`, `laguna`, `batangas`, `rizal`, `tarlac`, `nueva ecija`, `metro manila`, etc.).
  2. **Multi-Keyword In-Group Search + Chronological Feed Fallback** inside PH dump truck groups (rotates `"for rent"`, `"available"`, `"10 wheeler"`, `"howo"`, `"20cbm"`, `"arkila"` + `sorting_setting=CHRONOLOGICAL` feed).
  3. **Facebook Business Pages Search** (`https://www.facebook.com/search/pages/?q=...`) — targets legitimate PH dump truck rental companies with public `Message` buttons and phone numbers.
  4. **Facebook Marketplace Search** (`https://www.facebook.com/marketplace/search/?query=...`) — harvests rental dump truck listings (filtering out `For Sale Only` & `< 18 CBM` / wing vans) and normalizes `/marketplace/profile/<uid>` to `profile.php?id=<uid>`.

## Components Modified
1. **`dumptruck_agent.py`** — Config helpers (`resolve_daily_cap`, `resolve_active_hours`, `resolve_send_delay`), unlimited/configurable cap support (`daily_cap <= 0` unlimited, default `20`), 25+ broad PH queries, multi-keyword in-group rotation + chronological feed fallback, Facebook Pages extractor (`_search_facebook_pages`), Facebook Marketplace extractor (`_search_facebook_marketplace`), and `/marketplace/profile/<uid>` + exact operator/phone dedupe.
2. **`dumptruck_jobs.py`** — Support configurable `daily_cap` (default `20`, `0` = unlimited), `--always-harvest`, `--include-pages`, `--include-marketplace`, and new `loop` subcommand implementing the safe high-volume continuous pipeline (`8 AM – 9 PM` active window, 90–150s delay, 10–15 min break every 4–5 DMs, interleaved Messenger inbox watch).
3. **`dumptruck_app.py`** — Built-in Continuous High-Volume Loop inside `DumpTruckAgent.exe` (default ON via `DUMPTRUCK_CONTINUOUS_MODE=1`, writing live phase to `data/builtin_scheduler.json` + `data/loop_status.json`).
4. **`dumptruck_ui.py` & `ui/app.js`** — Display dynamic `Today X / 20` (or `Today X / ∞` when `0`), live continuous loop phase, and pass configured `DUMPTRUCK_DAILY_CAP` on manual `Run Autopilot LIVE`.
5. **`.env.example`, `groups.txt`, `setup_dumptruck_crons.ps1`, `build_exe.ps1`** — Document & wire all new pacing knobs + expanded regional group discovery queries, rebuild `DumpTruckAgent.exe` & `DumpTruckAgent-Portable.zip`.
6. **Obsidian Vault (`docs/`)** — Save complete plan + live execution & test report as linked Obsidian vault notes with updated `docs/README.md` index.
