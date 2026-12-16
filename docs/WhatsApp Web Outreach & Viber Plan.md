---
title: WhatsApp Web Outreach & Viber Fallback Plan
tags:
  - dumptruck-agent
  - whatsapp
  - viber
  - outreach
  - obsidian-live
created: 2026-12-16
updated: 2026-12-16
status: verified
---

# WhatsApp Web Outreach & Viber Fallback Plan

Vault Home: [[README]] · Related: [[Qwen Outreach Instructions]], [[Rental Specs & Pricing Rules]], [[learned_playbook]], [[Execution Log - 2026-12-15]]

> [!IMPORTANT]
> **Zero-API Sidecar:** `wa_outreach.py` runs alongside `DumpTruckAgent.exe` without touching Meta/WhatsApp paid APIs or `fb-account-2`. It reads `dumptruck_shortlist.csv` read-only and saves all outreach state separately in `data/wa_state.json`.

---

## 1. Two-Channel Routing Architecture

```mermaid
flowchart LR
    FB["Facebook Groups / Pages / Marketplace (DumpTruckAgent.exe)"] --> CSV["dumptruck_shortlist.csv"]
    GM["Google Maps PH Only (google_leads.py ?hl=en&gl=ph)"] --> GCSV["data/google_leads.csv"]
    CSV --> NORM["Normalize PH Mobile (639XXXXXXXXX)"]
    GCSV --> NORM
    NORM --> PRIO["Priority: FB Restricted / Failed -> Pending -> GoogleMaps -> FB Sent"]
    PRIO --> WA["Stage 1: wa_outreach.py (WhatsApp Web, --headless)"]
    WA -- "Compose box mounted" --> SENT["Qwen Taglish Inquiry -> Send -> data/wa_state.json"]
    WA -- "not_on_wa popup" --> VIBER["Stage 2 (Planned): viber_outreach.py (Viber Desktop viber:// + UIA)"]
    SENT --> WATCH["wa_outreach.py watch (Unread replies -> Qwen negotiation <= PHP 15,000)"]
```

---

## 2. Philippines-Only Google Maps Scraper (`google_leads.py`)

> [!TIP]
> **Scrape Only, Never Post Reviews:** `google_leads.py` harvests public phone numbers, mobile numbers from business websites, addresses, and Facebook Page URLs from Google Maps (`?hl=en&gl=ph`) without posting Google Reviews. Leads flow directly into `wa_outreach.py` (bypassing Facebook's new-account cold-DM restrictions) and optionally import FB-Page businesses (`--import-fb-shortlist`) into `dumptruck_shortlist.csv`.

- **Strict Philippines Geo-Lock (`is_philippines_lead`):** Rejects any foreign country cue or non-`+63` phone prefix and requires positive Philippine address/province/city or `+63`/`09` match.
- **Trucking Relevance Filter (`is_relevant_trucking_lead`):** Keeps dump truck, hauling, heavy equipment, earthworks, and aggregates listings while rejecting `Lipat Bahay` house movers, wing vans, car rentals, parts shops, and dummy numbers (`0999-999-9999`).
- **Website Contact Extractor:** When a Maps card only displays a landline + website URL, fetches the business homepage to extract PH mobile numbers (`09XX`/`+639`) and `facebook.com/...` Page links.

```bat
python google_leads.py scrape --max-queries 4 --per-query 12
python google_leads.py scrape --query "dump truck rental Cavite Philippines" --import-fb-shortlist
python google_leads.py list
```

---

## 3. WhatsApp Web Automation (`wa_outreach.py`)

### Key Features Implemented
- **Persistent Session (`wa-profile`):** Separate Chromium user-data directory (`wa-profile/`) so QR / phone-number linking happens once and persists across runs without colliding with Facebook (`fb-account-2`).
- **No Top Automation Banner / Stealth Launch:** `wa_browser()` strips both `--enable-automation` and `--no-sandbox` via `ignore_default_args`, passes `--disable-infobars` and `--disable-blink-features=AutomationControlled`, and sets `navigator.webdriver` to `undefined` *(without overriding `navigator.plugins`, which crashes WhatsApp Web's feature detector)*.
- **Proxy Auth Cache Priming:** If `DUMPTRUCK_PROXY_URL` carries credentials, primes `HttpAuthCache` before navigating to `https://web.whatsapp.com`.
- **PH Number Extraction & Priority Queue:** Normalizes `09...`, `+639...`, and `639...` from `Phone_Number` and `Post_Snippet` into `639XXXXXXXXX`, prioritizing `FB_DM` `Restricted` / `Failed` / `Pending` leads first.
- **Live DOM Selectors (Verified `2026-12-16`):**
  - Search box: `input[aria-label="Search or start a new chat"]` (`data-tab="3"`, `role="textbox"`).
  - Unregistered check: detects `"Phone number shared via url is invalid"` / `"not on WhatsApp"`, dismisses `OK`, marks `not_on_wa`, and pauses only `3–6s` before trying the next lead.
  - Post-send verification: confirms the compose box actually clears after Send/`Enter` before recording `sent`.
  - Reply watcher (`watch`): inspects `#main [data-id]` bubbles carrying `[data-pre-plain-text]` without outgoing check/tail icons, feeding replies back through Qwen + [[Qwen Outreach Instructions]].
- **Per-Run vs Daily Cap:** `--limit` caps sends **this run** independently of `DUMPTRUCK_DAILY_CAP` in `.env`.

### CLI Usage

```bat
python wa_outreach.py login
python wa_outreach.py list
python wa_outreach.py send --dry-run --ignore-hours
python wa_outreach.py send --limit 1
python wa_outreach.py send --headless
python wa_outreach.py watch --interval 60
python wa_outreach.py status
```

---

## 4. Live Verification Log (`2026-12-16`)

- **PH Google Maps scrape (`google_leads.py scrape --max-queries 2 --per-query 6 --scrolls 1`):** `6` verified PH trucking operators saved (`5` with mobile numbers, pulling extra mobiles + FB URLs off business websites) and merged into `wa_outreach.py list` (`14` mobile leads total).
- **Shortlist extraction (`list`):** `9` FB leads + `5` Google Maps PH mobile leads = `14` mobile leads ready for WhatsApp.
- **Live send run #1 (`#5` & `#8`):**
  - `#5 G1 Rentals` (`639***6461`, FB `Restricted`) → detected `not_on_wa` and skipped.
  - `#8 Jun Jhay` (`639***9802`, FB `Restricted`) → Qwen Taglish message dispatched; visually verified `3:00 PM ✓✓` delivered bubble in WhatsApp Web.
- **Live send run #2 (`#12`, `#13`, `#16`):**
  - `#12 D.A.C Heavy Equipment Rental` (`639***2937`) → `not_on_wa` (`5s` skip).
  - `#13 Gee Yeo Jaguar` (`639***9040`) → `not_on_wa` (`6s` skip).
  - `#16 Christian Pales` (`639***9225`, Cebu) → Qwen message dispatched; visually verified `3:52 PM ✓✓` delivered bubble.
- **Banner-free stealth + `watch` check:** Verified `--no-sandbox` and `--enable-automation` absent from `chrome.exe`, `navigator.webdriver` undefined, headed WhatsApp Web ready in `3.1s`, and `wa_outreach.py watch --once --headless` exited `0` with `0` leftover `chrome.exe` processes.

---

## 5. Viber Fallback Workaround Plan (Next Phase)

> [!NOTE]
> **Why Viber Needs Desktop Automation (Not File Writes):**
> On this machine, `%LOCALAPPDATA%\Viber\Viber.exe` (`Qt6`) and `%APPDATA%\ViberPC\config.db` (plain `SQLite format 3` header) exist, with no linked `<phone>` subfolder yet. Writing to local `.db` files cannot send network messages over Viber's encrypted TCP protocol — local DB reads only help read incoming replies without UI scraping.

- **Stage 1 (`WhatsApp --headless`):** Filters out WhatsApp-reachable leads silently in the background.
- **Stage 2 (`viber_outreach.py`, foreground desktop):**
  1. Target `not_on_wa` rows from `data/wa_state.json` plus any post mentioning `"viber"` (`#5`, `#12`, `#13`).
  2. Open chat directly via `viber://chat?number=%2B639XXXXXXXXX` (fallback to Viber Desktop search box if deep-link skips unsaved numbers).
  3. Inspect Qt6 UI via Windows UI Automation (`uiautomation`) for `"not a Viber user"` dialogs (`not_on_viber`), paste Qwen Taglish copy via clipboard (`Ctrl+V` to preserve `₱`), press `Enter`, and log in `data/viber_state.json`.
  4. Once `Viber.exe` is signed in, inspect `ViberPC\<phone>\viber.db` to see whether incoming replies can be read directly from SQLite.
