---
title: Continuous Loop & Broad Multi-Source Search Plan
tags:
  - dumptruck-agent
  - plan
  - broad-search
  - continuous-loop
  - standalone-exe
created: 2026-12-15
updated: 2026-12-15
status: implemented
---

# Continuous Loop & Broad Multi-Source Search Plan

Part of [[README|Dump Truck Agent Vault]] · See also: [[Execution Log - 2026-12-15]], [[Dump Truck Agent - How It Works]], [[Rental Specs & Pricing Rules]], [[Facebook Groups & Lead Pipeline]], [[Troubleshooting & Controls]].

## 1. Approved Operating Strategy (Option 1 — Safe High-Volume)

To maximize lead discovery while protecting the logged-in Facebook account from anti-spam blocks:

| Capability | Policy | Configurable via `.env` |
|---|---|---|
| **Facebook Search & Harvesting** | **Unlimited / Continuous** across 4 channels | `DUMPTRUCK_CONTINUOUS_MODE=1` |
| **Cold Messenger DMs (new operators)** | **20 / day default** (`0` = Unlimited for spare FB accounts) | `DUMPTRUCK_DAILY_CAP=20` |
| **Messenger Replies & Negotiation (`<= ₱15,000`)** | **Unlimited & Continuous** (never counted against cold DM cap) | Always ON when unpaused |
| **Active Dispatch Window** | **8:00 AM – 9:00 PM Manila time** (`0-24` for 24/7) | `DUMPTRUCK_ACTIVE_HOURS=8-21` |
| **Per-Message Pacing** | **~95–150s random jitter** (`115s` base) + **12m break every 4 DMs** | `DUMPTRUCK_SEND_DELAY_SEC=115` |
| **Cycle Rest** | **90s** interruptible rest between loops (instant stop on `PAUSE_AUTOMATION`) | `DUMPTRUCK_LOOP_REST_SEC=90` |

## 2. Broad Multi-Source Search (4 Facebook Channels)

Every search cycle (`dumptruck_agent.py search` / `dumptruck_jobs.py loop`) rotates across **4 distinct Facebook channels** — still strictly enforcing **10W/12W `>= 18 CBM` standard dump trucks, NO wing type, target `<= ₱15,000`**:

1. **Global Facebook Posts (`28` PH Queries):**
   - Taglish: `pa rent dump truck`, `pa arkila dump truck`, `available 10 wheeler dump truck`, `dumptruck for rent`
   - Brands & Capacity: `howo`, `shacman`, `sinotruk`, `faw`, `isuzu giga`, `hino 10 wheeler`, `18cbm`, `20 cbm`, `22cbm`, `18 cubic`, `12 wheeler`
   - Regional PH Hotspots: `bulacan`, `pampanga`, `cavite`, `laguna`, `batangas`, `rizal`, `tarlac`, `nueva ecija`, `metro manila`
2. **Multi-Keyword In-Group Search + Chronological Feed:**
   - Rotates in-group queries (`for rent`, `available`, `10 wheeler`, `howo`, `20cbm`, `arkila`) across all active Public/Joined groups in `facebook_groups.csv`.
   - Falls back to `sorting_setting=CHRONOLOGICAL` (New Posts) whenever in-group search yields `< 2` posts.
3. **Facebook Business Pages (`facebook.com/search/pages/?q=...`):**
   - Targets commercial PH dump truck rental fleets with public `Message` buttons and phone numbers.
4. **Facebook Marketplace (`facebook.com/marketplace/search/?query=...`):**
   - Pre-filters rental dump truck listings (skipping `For Sale Only`, wing vans, and mini-dumps), extracts seller name/profile, and normalizes `/marketplace/profile/<uid>` to `profile.php?id=<uid>` to prevent duplicates.

## 3. Continuous Interleaved Pipeline

```mermaid
flowchart TD
    A["Check PAUSE_AUTOMATION & Checkpoint Cooldown"] --> B["Check Active Window (8 AM - 9 PM Manila)"]
    B --> C["1. Broad Search (Global Posts + 3 FB Groups + FB Pages + FB Marketplace)"]
    C --> D["Save New Leads Live -> dumptruck_shortlist.csv (Deduplicated)"]
    D --> E{"Cold DMs Today < Cap\n(or Cap == 0 Unlimited)?"}
    E -- Yes --> F["2. Comment + Messenger DM (Batch of 2, ~95-150s jitter)"]
    E -- No --> G["Skip Cold DM (Keep Search & Replies Running)"]
    F --> H["3. Every 2nd Cycle: Watch Messenger Inbox (Unlimited Replies & <= ₱15k Negotiation)"]
    G --> H
    H --> I{"4 Cold DMs Sent\nSince Last Break?"}
    I -- Yes --> J["Human Pacing Break (~10-15 min)"]
    I -- No --> K["Short Rest (~90s) + Watchdog Refresh"]
    J --> A
    K --> A
```

## 4. Standalone Portable EXE (`DumpTruckAgent.exe`)
- Built via `build_exe.ps1 -OneFile` into `dist/DumpTruckAgent-Portable/` and `dist/DumpTruckAgent-Portable.zip`.
- **Zero Python / Zero Hermes required** on another Windows PC (only Google Chrome + `.env` API key).
- Auto-launches Chrome `:9227`, Dashboard (`http://127.0.0.1:8789`), and the built-in Continuous Safe High-Volume Loop.
- All leads, groups, logs, and state save permanently in the same folder next to `DumpTruckAgent.exe`.
