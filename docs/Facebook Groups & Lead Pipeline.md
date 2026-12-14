---
title: Facebook Groups & Lead Pipeline
tags:
  - dumptruck-agent
  - facebook-groups
  - leads
  - pipeline
updated: 2026-12-14
status: active
---

# Facebook Groups & Lead Pipeline

## 1. How Group Discovery Works (`facebook_groups.csv`)
- `discover-groups` crawls:
  1. Your logged-in account's **Joined Groups** (`facebook.com/groups/joins/`)
  2. **Facebook Group Search** (`facebook.com/search/groups/?q=...`) using `QUERY:` lines in `groups.txt`
  3. Manual URLs pinned in `groups.txt` or added via the Dashboard (`http://127.0.0.1:8789`)
- **Noise Filter (`is_relevant_dumptruck_group`):** Automatically excludes personal/anime/high-school/job-hiring groups, wing-van groups, lipat-bahay moving groups, spare-parts groups, mini-dump/elf-only groups, and boom-truck-only groups.
- **Priority Ordering:** Direct PH Dump Truck Rental & Hauling groups sort to the top so every search cycle hits high-yield feeds first.

> [!tip] Unlocking Private Dump Truck Groups
> Large groups like *DUMPTRUCK 10w & 12w HAULING AND RENTAL* are **Private**. When the agent sees `"This group is private"`, it marks `Privacy = Private` in `facebook_groups.csv` and skips scrolling. Simply open those URLs in Chrome `:9227` and click **Join group** once — once approved, the agent automatically scans their feeds!

---

## 2. Live Scraping Architecture (`dumptruck_agent.py`)
- **Virtualized Feed Protection (`_scroll_and_extract_posts`):** Modern Facebook unmounts off-screen cards during scrolling. The scraper collects `[aria-posinset]` and `div[role="article"]` cards incrementally at **every scroll step** (ignoring inline `Comment by` / `Reply by` nodes and `/search/posts` pseudo-links), clicking `"See more"` so full specs and rates are captured.
- **Direct Messenger ID Extraction (`normalize_scraped_post`):** Automatically extracts numeric user/page IDs from `/groups/<gid>/user/<uid>/` into `Messenger_Thread_ID` and `Author_Profile_URL`, plus reconstructs canonical `https://www.facebook.com/groups/<gid>/posts/<post_id>` URLs from `set=pcb.<id>` links.

---

## 3. Current Verified Live Pipeline (as of 2026-12-14)
- **Active Clean PH Groups Tracked (`facebook_groups.csv`):** 22 verified dump truck & heavy equipment groups (e.g., *Dumptruck For Rent Philippines*, *Dump Truck Rental Philippines*, *HAULING PROJECT FOR DUMP TRUCKS 12W&10WHEELER*, *Heavy Equipment and Trucks Philippines*, *Dump truck Rental and Sales, Heavy Equipment, Quarry, fuel Construction*).
- **First Verified Live Qualified Lead (`dumptruck_shortlist.csv`):**
  - **Andrei Bondoc** (*Construction Materials & Hauling Philippines*) — **`10-Wheeler Dump Truck (20-26 CBM)`** (`> 18 CBM`, standard dump truck, not wing type), phone `0962-714-2219`, Messenger Thread ID `61591837016987`.

---

## Related Notes
- [[Dump Truck Agent - How It Works]]
- [[Rental Specs & Pricing Rules]]
- [[Troubleshooting & Controls]]
