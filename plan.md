# Plan — Search Quality, Yield & Reliability Polish (`Dump Truck Agent`)

**Goal:** Make the Dump Truck Agent's lead discovery, filtering, and outreach **significantly cleaner, higher-yield, and lower-noise** based on 7 real bottlenecks observed in live Facebook runs on Chrome `:9227`.

---

## Audit Findings (7 Concrete Gaps Found in Live Data)

| # | Gap Observed in Live Runs | Impact | Proposed Fix |
|---|---|---|---|
| **1** | **Global Search recycles the same old "Top Posts"** (`+0` new leads on repeat runs) | Search stagnates after 1–2 cycles | Click Facebook's **`Recent Posts`** toggle switch on `/search/posts/` on alternate cycles to pull **today's & this week's fresh posts** |
| **2** | **Photo / Flyer-only posts are missed** (`"Available PM!"` + specs inside image) | Misses PH truck owners who post rate-card flyers | Extract Facebook's built-in **`<img alt="...">` OCR text** (`text that says '...'`) and append to `post_text` before screening (zero extra cost/latency) |
| **3** | **Zero Comment-Mining on `"LF / Looking For Dump Truck"` posts** | ~40–50% of search posts are `"LF 10W/18CBM"` with **5–25 active truck owners commenting underneath** — currently all skipped | Add **LF Comment-Miner**: open top 2 LF dump truck posts per cycle, expand comments, extract owner offers (`available`, `units`, `10w`, `howo`, `cbm`, phone) & qualify via Qwen |
| **4** | **Financing / Truck Dealers slip through as rental leads** (e.g. `Howo Sinotruk PH` Row #8 had truncated `… See more` hiding *"Low Down Payment / In-house Financing"*) | Wastes cold DMs on truck dealerships selling brand-new units | Add financing/dealer keywords to `_SALE_ONLY_RE` (`low down payment`, `downpayment`, `in-house financing`, `bank financing`, `amortization`, `brand new unit`) + retry `"See more"` & prefer expanded text over truncated `… See more` |
| **5** | **Off-topic & zero-yield groups still waste scan slots** (`ALL PARTS`, `BUY N SELL`, `Dropside`, `10-wheeler trucks for sale`, duplicate `heavyequipmentph`) | Burns 40%+ of group scan time on non-rental groups | Tighten `is_relevant_dumptruck_group()`, prune noise groups, and add **yield-weighted rotation** (high-yield groups scanned 2x more often; repeated 0-hit groups cool down automatically) |
| **6** | **Same-fleet duplicate accounts waste DMs** (`Angelle Fuentes` & `RAA Hauling` share `0969-057-5027`) | Double-messages the same dispatcher under two FB accounts | Normalize PH mobile numbers (`+639` → `09` digits) in `merge_lead()` and deduplicate/block same-phone duplicates |
| **7** | **Messenger `tid=pending` after `/messages/new/` cold DM** | Direct convo URL & thread matching lag until next inbox scan | Poll `window.location.href` for up to `6s` after sending on `/messages/new/` so `Messenger_Thread_ID` (`/messages/e2ee/t/<id>` or `/messages/t/<id>`) is captured & saved immediately to CSV + Dashboard clickable link |

---

## Proposed Changes (By Priority & Module)

### Phase 1 — Precision & Noise Elimination (`dumptruck_safety.py`, `dumptruck_agent.py`)
1. **[MODIFY] [dumptruck_safety.py](file:///c:/Users/User/Desktop/Dump%20Truck%20Agent/dumptruck_safety.py)**
   - Expand `_SALE_ONLY_RE` to reject truck dealerships & financing ads (`low down payment`, `downpayment`, `in-house financing`, `bank financing`, `flexible financing`, `monthly amortization`, `brand new unit`, `released through financing`) unless explicit rental keywords (`for rent`, `rental`, `pa-arkila`, `per day`, `per trip`) are present.
   - Tighten `_GROUP_EXCLUDE_RE` to reject `buy n sell`, `buy and sell`, `buy & sell`, `all parts`, `engine parts`, `dropside`, and `trucks for sale`.
2. **[MODIFY] [dumptruck_agent.py](file:///c:/Users/User/Desktop/Dump%20Truck%20Agent/dumptruck_agent.py)**
   - **Phone-number normalization & dedupe in `merge_lead()`:** Normalize PH numbers (`+63` → `0`, strip spaces/hyphens) and skip duplicate leads sharing the same 11-digit PH mobile number (`09XXXXXXXXX`) so one dispatcher isn't messaged twice from alias accounts.
   - **Expanded-over-truncated post dedupe in `_scroll_and_extract_posts()`:** Retry `"See more"` expansion once if truncated cards remain, and replace any previously captured `… See more` card when the expanded version appears on the next scroll step.

---

### Phase 2 — High-Yield Broad Discovery (`dumptruck_agent.py`, `dumptruck_jobs.py`)
3. **[MODIFY] [dumptruck_agent.py](file:///c:/Users/User/Desktop/Dump%20Truck%20Agent/dumptruck_agent.py)**
   - **Facebook `Recent Posts` Toggle (`_enable_recent_posts_filter()`):** On `/search/posts/?q=...`, toggle Facebook's `"Recent Posts"` filter switch (`input[aria-label*="Recent Posts"]` / `div[role="switch"]`) on alternating runs so the agent continuously harvests **fresh daily posts** instead of old recycled top posts.
   - **Level 1 Photo / Flyer Alt-Text OCR (`<img alt>` extraction):** Inside `_extract_posts_from_page()`, collect non-generic `<img alt="...">` strings (specifically `text that says '...'` and flyer text) and append `[IMAGE_OCR]: ...` to `post_text` so photo-only/flyer dump truck ads qualify cleanly.
   - **LF Comment-Miner (`_mine_comments_from_lf_posts()`):** During `run_search()`, collect up to 2 `"LF / Looking For"` dump truck posts that have a valid `post_url`, open them, click `"View more comments"` once, extract `div[role="article"][aria-label^="Comment by"]` commenter name + profile URL + comment text, and pass genuine owner offers through `_ingest_posts()` (tagged `Source: LF Comment`).
   - **Yield-Weighted Group Rotation:** Track `Zero_Hit_Streak` in `data/dumptruck_state.json` per group ID. Proven groups (`Matching_Posts_Found > 0`) stay at the front of rotation; groups with `>= 4` consecutive `0`-hit scans are scanned only once every 4th cycle instead of every run.

---

### Phase 3 — Messenger Thread Capture & Dashboard Convo Links (`dumptruck_agent.py`, `ui/app.js`)
4. **[MODIFY] [dumptruck_agent.py](file:///c:/Users/User/Desktop/Dump%20Truck%20Agent/dumptruck_agent.py)**
   - After `send=True` in `_send_messenger_dm_from_profile_or_thread()`, poll `window.location.href` every `0.5s` (up to `6s`) to catch Facebook's async redirect from `/messages/new/` → `/messages/e2ee/t/<ID>/` or `/messages/t/<ID>/` and store `Messenger_Thread_ID` immediately.
5. **[MODIFY] [ui/app.js](file:///c:/Users/User/Desktop/Dump%20Truck%20Agent/ui/app.js)**
   - Whenever a lead row has a saved `Messenger_Thread_ID`, render a clickable **`Open Chat`** badge/link (`https://www.facebook.com/messages/t/<tid>`) right inside the Outreach column of the Dashboard so you can jump straight to any conversation in 1 click!

---

### Phase 4 — Rebuild, Verify & Document
6. **Unit Tests (`tests/test_search_polish.py`):**
   - Test financing/dealer rejection vs legitimate `for sale or for rent` offers.
   - Test PH phone-number normalization & same-fleet deduplication (`+63 969-057-5027` == `09690575027`).
   - Test `<img alt>` OCR text appending & `Recent Posts` toggle / LF comment normalization.
   - Test yield-weighted group selection & `Zero_Hit_Streak` cooldown.
7. **Live Verification on Chrome `:9227` (Read-Only):**
   - Prune off-topic groups in `facebook_groups.csv` & flag/clean financing dealer row (`Howo Sinotruk PH`) + duplicate phone (`RAA Hauling`).
   - Run 1 live search verifying `Recent Posts`, `<img alt>` OCR, and LF Comment-Mining in action.
8. **Rebuild & Package:**
   - Rebuild `dist/DumpTruckAgent-Portable.zip` AND `dist/DumpTruckAgent-WithData.zip`, smoke-test `.exe`, update Obsidian vault (`docs/`), and push clean code to `origin/main`.

---

## Quick Decision Before Execution
- **Default:** Execute **all 4 phases** cleanly (with unit tests + live read-only test + rebuilt `.exe` + Obsidian update).
- Sabihin mo lang **"approve"** / **"go"** kung okay lahat, o kung may gusto kang idagdag/tanggalin sa listahan.
