---
title: Railway Hub Deployment Guide (Online PostgreSQL + Multi-PC Fleet Monitor)
tags:
  - dumptruck-agent
  - railway
  - postgres
  - monitoring
  - architecture
created: 2026-12-15
updated: 2026-12-15
status: active
---

# Railway Control Tower — Deployment & Multi-PC Setup Guide

Vault Home: [[README]] · Related: [[Continuous Loop & Broad Search Plan]], [[Execution Log - 2026-12-15]]

## 1. Architecture (Hub-and-Spoke)

Facebook blocks datacenter IPs quickly, so **Chrome `:9227` stays on your local Windows PC(s)** (residential IP), while **Railway hosts the online PostgreSQL database + Fleet Monitoring Dashboard + Error Telemetry API**.

```mermaid
flowchart LR
    PC1["PC-1 (DumpTruckAgent.exe + Chrome :9227)"] -->|HTTPS Sync + Heartbeat + Error Events| HUB
    PC2["PC-2 (DumpTruckAgent.exe + Chrome :9227)"] -->|HTTPS Sync + Heartbeat + Error Events| HUB
    HUB["Railway Control Tower (hub_server.py + hub_ui/)"] <--> PG[("Railway PostgreSQL")]
    USER["Your Phone / Laptop Browser"] -->|Password-Protected HTTPS| HUB
```

### What Syncs Automatically (Even with Only 1 PC Running)
- **Scraped Leads (`leads` table):** Every qualified `>= 18 CBM` 10W dump truck lead, Messenger thread ID, and extracted PHP quote uploads immediately to Railway PostgreSQL.
- **Zero Blank New PCs:** When you launch `DumpTruckAgent.exe` on a new PC with the same `.env` Hub credentials, it automatically pulls existing leads from Railway PostgreSQL on startup.
- **Global Anti-Double-DM Lock (`/api/sync/claim`):** Before any PC sends a cold DM, it checks Railway PostgreSQL by profile URL, normalized PH phone (`09XXXXXXXXX`), post URL, and operator name — preventing PC-1 and PC-2 from ever messaging the same operator twice.
- **Live PC Health & Failure Diagnostics (`workers` + `events` tables):** Every PC sends heartbeats (Online/Offline, Chrome `:9227` status, current loop phase, daily DM quota, last 30 log lines) and structured failure events (`facebook_checkpoint`, `facebook_login_required`, `message_button_not_found`, `comment_box_not_found`, `loop_exception`).
- **Remote Pause / Resume:** One click on any PC card in the Railway dashboard writes/removes `data/PAUSE_AUTOMATION` on that PC on its next heartbeat.
- **Offline-First Resilience:** If Railway or internet drops temporarily, `DumpTruckAgent.exe` keeps saving to local CSVs and syncs cleanly when online again.

---

## 2. Deploy to Railway (3 Minutes)

1. Go to [railway.com](https://railway.com) → **New Project** → **Deploy from GitHub repo**.
2. Select **`homecartelmarketing-lgtm/Dump-Truck-Agent-`** (`main` branch).
   - Railway auto-detects `Dockerfile` and `railway.json` (healthcheck: `/health`).
3. Inside the same Railway project, click **+ New** → **Database** → **Add PostgreSQL**.
4. Open the **Dump-Truck-Agent-** web service → **Variables** tab → add:
   - `DATABASE_URL` = `${{Postgres.DATABASE_URL}}` *(Railway variable reference to your new Postgres service)*
   - `HUB_API_TOKEN` = *(any strong secret string, e.g. `dt-hub-2026-secret-99`)* — used by your local `.exe` PCs
   - `HUB_ADMIN_PASSWORD` = *(your dashboard login password)* — protects your online dashboard
5. Go to **Settings** → **Networking** → **Generate Domain**.
   - You will get a URL like `https://dump-truck-agent-production.up.railway.app`.
   - Open it in your phone or browser and sign in with `HUB_ADMIN_PASSWORD`.

---

## 3. Connect Any Local Windows PC Running `DumpTruckAgent.exe`

Open `.env` beside `DumpTruckAgent.exe` on each PC and add these 3 lines:

```env
DUMPTRUCK_HUB_URL=https://your-app.up.railway.app
DUMPTRUCK_HUB_TOKEN=your-same-HUB_API_TOKEN
DUMPTRUCK_WORKER_NAME=PC-1
```

- On a second PC, change `DUMPTRUCK_WORKER_NAME=PC-2` (use a different Facebook account per PC to stay under Meta's per-account cold-DM limit).
- Restart `DumpTruckAgent.exe` — you should see:
  `[OK] Railway Hub sync enabled (...)` and `[OK] Cloud DB synced (...)`.

---

## 4. Key Files Added

| File | Purpose |
|---|---|
| `hub_db.py` | Dual PostgreSQL (`psycopg`) + SQLite schema (`workers`, `leads`, `groups`, `events`) & atomic claim dedupe |
| `hub_server.py` | Hosted Railway HTTP server (`/health`, Bearer-protected `/api/sync/*`, cookie-protected `/api/dashboard`, `/api/export.csv`, `/api/workers/pause`) |
| `hub_ui/{index.html,styles.css,app.js}` | Responsive Railway Control Tower dashboard (PC health cards, Failure Diagnostics log, combined leads table, 1-click Export CSV) |
| `dumptruck_hub_client.py` | Zero-dependency offline-first sync client bundled inside `DumpTruckAgent.exe` |
| `Dockerfile`, `railway.json`, `requirements-railway.txt` | Ready-to-deploy Railway container config |
| `tests/test_railway_hub_and_sync.py` | End-to-end automated tests (auth, multi-PC claim lock, failure telemetry, remote pause/resume, CSV export) |
