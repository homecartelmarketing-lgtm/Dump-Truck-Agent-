---
title: Dump Truck Agent - How It Works
tags:
  - dumptruck-agent
  - facebook
  - facebook-groups
  - messenger
  - hermes
  - automation
  - runbook
updated: 2026-12-14
status: active
---

# Dump Truck Agent — How It Works

> [!summary] What It Does (Simple Version)
> Think of the agent as a sourcing assistant with **3 parts**:
> 1. **Dedicated Chrome (`:9227`)** = its hands and eyes (searches PH Facebook Groups, reads posts, comments, and chats on Facebook Messenger).
> 2. **Qwen AI (`qwen3.8-flash` via dedicated `DumptruckAgentJohncel` API key)** = its brain (qualifies `>= 18 CBM` 10-wheeler dump trucks, rejects wing vans, extracts PHP rates, and writes natural Taglish replies).
> 3. **Hermes (`dump-truck-agent` profile)** = its alarm clock & manager (runs automatic hourly discovery/outreach, 20-minute Messenger checks, 15-minute watchdog health checks, and nightly memory digests).
>
> **Set-and-forget:** Keep dedicated Chrome (`:9227`) open & signed into Facebook, and open **`open_dashboard.bat`** (`http://127.0.0.1:8789`) anytime to monitor live countdowns, FB groups, leads, PHP rates, and logs.

---

## 1. System Architecture

```mermaid
flowchart TD
    Cron["Hermes Background Crons<br/>(profile: dump-truck-agent)"] --> Jobs["dumptruck_jobs.py<br/>(discover / harvest / drive / watch / watchdog)"]
    User["Operator<br/>(open_dashboard.bat / open_hermes.bat)"] --> Jobs
    User --> UI["dumptruck_ui.py + ui/<br/>(Dashboard 127.0.0.1:8789)"]
    Jobs --> Lock["dumptruck_lock.py<br/>(PID Mutex :9227)"]
    Jobs --> LLM["dumptruck_llm.py<br/>(Qwen 3.8 Flash · DumptruckAgentJohncel Key)"]
    Jobs --> Safety["dumptruck_safety.py<br/>(>=18 CBM / No Wing Type / Allowlist / Checkpoint)"]
    Jobs --> Agent["dumptruck_agent.py<br/>(Chrome CDP :9227 Controller)"]
    Agent --> Proxy["dumptruck_proxy.py<br/>(Optional Loopback :9228)"]
    Agent --> Chrome["Dedicated Chrome :9227<br/>(Isolated Facebook Profile)"]
    Proxy -.-> Chrome
    Chrome --> FB["Facebook Groups & facebook.com/messages/t/"]
    Agent --> GroupsCSV["facebook_groups.csv"]
    Agent --> LeadsCSV["dumptruck_shortlist.csv"]
    Agent --> State["data/dumptruck_state.json"]
    Playbook["[[learned_playbook]]"] --> LLM
```

---

## 2. End-to-End Pipeline Flow

1. **Discover PH Dump Truck Facebook Groups (`discover-groups`):**
   - Crawls Facebook Group Search (`10 wheeler 18/20/22 cbm dump truck for rent philippines`, etc.), your Joined Groups, and editable `groups.txt`.
   - Filters out personal, anime, job-hiring, wing-van, lipat-bahay, mini-dump, and spare-parts groups via `is_relevant_dumptruck_group()`, prioritizing high-signal Dump Truck & Heavy Equipment groups into `facebook_groups.csv`.
2. **Search & Qualify `>= 18 CBM` 10-Wheeler Dump Trucks (`search` / `drive`):**
   - Scans BOTH global Facebook post search and discovered group feeds incrementally across virtualized `[aria-posinset]` scroll steps.
   - Extracts canonical post URLs (`pcb.<id>` / `/posts/`), operator names, profile URLs, direct Messenger IDs (`/user/<id>/`), phone numbers, and PHP rates.
   - Enforces [[Rental Specs & Pricing Rules]]: **10-wheeler standard dump truck ONLY (NO wing type)**, **`>= 18 CBM`** (bigger than 18 CBM at `<= ₱15,000` = **Best Value**), rejecting LF/Looking For, For Sale Only, `< 18 CBM`, and wing vans.
3. **Engage Matched Operators (`engage` / `drive --send`):**
   - Rotates across **4 natural Taglish/English templates** in `inquiry_template.txt` (never sends identical copy-paste spam).
   - Claims `(post_key, channel)` in `data/dumptruck_state.json` **before** typing/sending to guarantee zero double-comments or double-DMs.
   - Posts comment under the matching group post + sends Facebook Messenger DM asking for PHP rate (`<= ₱15,000` target), 10W standard dump truck confirmation, exact CBM, driver/diesel inclusions, unit count, and garage location.
4. **Watch Messenger Inbox & Negotiate Toward `<= ₱15,000` (`inbox` / `watch`):**
   - Stays strictly on `https://www.facebook.com/messages/t/` and `/messages/requests/` (never navigates to `messenger.com`).
   - Enforces strict shortlist allowlist — personal/family/unrelated Facebook chats are **never** touched.
   - Classifies message bubbles (`me` vs `them`) so our own outgoing DMs never corrupt extracted quotes or trigger self-replies.
   - Extracts PHP monthly/daily/per-trip/per-CBM rates + driver/diesel inclusions into `dumptruck_shortlist.csv`, grades each lead (`Best Value >18 CBM <= ₱15k`, `On Target <= ₱15k`, or `Above ₱15k — Negotiate`), and sends **1 polite Taglish negotiation follow-up** if quoted above `₱15,000`.
5. **Nightly Hermes Learning (`dumptruck-daily-learning`):**
   - Every evening at `19:15`, Hermes (`dump-truck-agent`) reviews the day's logs, groups, quotes, and `needs_human` queue, updating `MEMORY.md` and writing `data/daily_digests/YYYY-MM-DD.md`.

---

## 3. Active Hermes Cron Schedule (Profile: `dump-truck-agent`)

Managed by `setup_dumptruck_crons.ps1` (staggered off Warehouse `:00`/`:20` and Freight slots):

| Job Name | Schedule (Asia/Manila) | Mode | Purpose |
|---|---|---|---|
| `dumptruck-autopilot` | `10 9-19 * * *` (hourly `:10`, 9 AM–7 PM) | `no-agent` script | Group/search top-up (`Pending < 5`) + max **2 operators/batch**, **5/day cap**, **45s jitter** |
| `dumptruck-inbox-watch` | `5,25,45 9-20 * * *` (every 20 min) | `no-agent` script | Checks Messenger + Message Requests, extracts PHP quotes, sends validated follow-ups/negotiations |
| `dumptruck-health-watchdog` | `*/15 * * * *` (every 15 min) | `no-agent` script | Writes `data/watchdog_status.json` (Chrome `:9227`, pause/cooldown, groups & lead counts) |
| `dumptruck-daily-learning` | `15 19 * * *` (7:15 PM daily) | Hermes agent (`--continuity`) | Updates persistent `MEMORY.md` and writes daily Taglish summary to `data/daily_digests/` |

---

## 4. Non-Negotiable Safety Guardrails

> [!danger] Hard-Coded Protections (Never Disable)
> 1. **Facebook-Only Channel Lock:** Strictly `https://*.facebook.com` (`Groups` + `facebook.com/messages/t/`). Blocks `messenger.com` direct nav, `wa.me`, `t.me`, and external spam links.
> 2. **Strict Messenger Allowlist:** `inbox` ONLY replies to contacted leads tracked in `dumptruck_shortlist.csv` (`Contacted` / `Replied` / `Quoted`), never personal/family chats or uncontacted `Pending` names.
> 3. **Sender-Attributed Inbox (`me` vs `them`):** Never extracts quotes from our own DM questions and never self-replies when our own message is the latest bubble.
> 4. **24h Checkpoint Protection:** Any Facebook checkpoint, 2FA challenge, CAPTCHA, or temporary block immediately sets a protected 24h `facebook_checkpoint` lock (requires manual resolution + `run_automation.bat clear-cooldown --force`).
> 5. **Kill Switch:** `data/PAUSE_AUTOMATION` immediately blocks all live `--send` actions (comments, DMs, inbox replies) and triggers a clear dashboard warning toast.
> 6. **Strict Port & Workspace Fence:** Chrome `:9227`, Proxy `:9228`, Dashboard `:8789`, Hermes `dump-truck-agent`. Zero overlap with Warehouse (`:9225`/`:8787`) or Freight (`:9223`/`:8000`).

---

## 5. Local Operations Dashboard (`http://127.0.0.1:8789`)

Double-click **`open_dashboard.bat`** anytime to launch or open **`http://127.0.0.1:8789`**.

### 4 Signs the Automation Is Actively Running
1. **Top Health Strip:** `Chrome :9227 = Online` (green), `Hermes = Running`, `FB Groups > 0`, `Today = X / 5`.
2. **Manila Dispatch Timeline:** Red time needle moving across `09:00–20:00` with live countdowns for `Autopilot Dispatch`, `Messenger Watch`, `Health Watchdog`, and `Hermes Daily Digest`.
3. **18 CBM Dump Truck Rental Leads Table:** Leads appear with `Best Value (>18 CBM <= ₱15k)`, `On Target (<= ₱15k)`, or `Above ₱15k — Negotiate` badges plus `C:` (Comment) and `DM:` statuses.
4. **Live Automation Log:** Timestamped `[WATCHDOG]`, `[DRIVE]`, `[WATCH]`, and `[UI]` entries updating in `data/dumptruck_live.log`.

---

## 6. Key Project Files

| File | Role |
|---|---|
| `open_dashboard.bat` | One-click launcher for Local Operations Dashboard (`http://127.0.0.1:8789`) |
| `open_hermes.bat` | Launches Chrome `:9227`, checks Facebook login, opens `hermes -p dump-truck-agent` |
| `run_automation.bat` | Interactive Windows control panel & CLI shortcuts (`start`, `discover`, `search`, `drive`, `dry`, `inbox`, `pause`, `resume`) |
| `dumptruck_agent.py` | Main Chrome CDP `:9227` engine (`launch`, `status`, `check-login`, `discover-groups`, `search`, `engage`, `inbox`, `reply`, `auto`) |
| `dumptruck_jobs.py` | Cron job orchestrator (`discover`, `harvest`, `drive`, `watch`, `watchdog`) |
| `dumptruck_llm.py` | Qwen `qwen3.8-flash` client (`DumptruckAgentJohncel` key), PHP quote parser, Taglish drafter |
| `dumptruck_safety.py` | `>= 18 CBM` + no wing-type screening, group relevance filter, URL allowlist, checkpoint/login gates |
| `dumptruck_state.py` / `dumptruck_lock.py` | Crash-safe JSON state (`data/dumptruck_state.json`) & PID-verified lock (`data/facebook_9227.lock`) |
| `dumptruck_ui.py` + `ui/` | Loopback-only (`127.0.0.1:8789`) dashboard server & frontend |
| `rental_spec.txt` / `inquiry_template.txt` / `groups.txt` | Plain-text editable specs, 4 rotated Taglish templates, and seed FB groups |
| `facebook_groups.csv` / `dumptruck_shortlist.csv` | Master FB Group directory & 18+ CBM rental quote comparison sheet |
| `.env` | Local-only gitignored secrets (`DumptruckAgentJohncel` Qwen API key — never committed) |

---

## Related Notes
- [[README]] — Vault index
- [[Rental Specs & Pricing Rules]] — Exact truck, capacity, wing-type, and `<= ₱15,000` negotiation rules
- [[Facebook Groups & Lead Pipeline]] — Discovery, Private vs Public groups, and live scraping details
- [[learned_playbook]] — Approved reply rules & Pending Human Review
- [[Troubleshooting & Controls]] — Recovery, port map, and live fixes log
- [[2026-12-14-dumptruck-agent-design]] — Original architecture spec
