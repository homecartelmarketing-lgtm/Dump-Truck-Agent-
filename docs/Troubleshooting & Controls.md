---
title: Troubleshooting & Controls
tags:
  - dumptruck-agent
  - troubleshooting
  - operations
  - ports
updated: 2026-12-14
status: active
---

# Troubleshooting & Controls

## 1. Port & Profile Isolation Map (All Local Agents)

| Agent Project | Hermes Profile | Chrome CDP | Proxy Bridge | Web Dashboard / API |
|---|---|---|---|---|
| **Dump Truck Agent** | `dump-truck-agent` | `:9227` | `:9228` | `http://127.0.0.1:8789` |
| **Warehouse Agent** | `warehouse-agent` | `:9225` | `:9226` | `http://127.0.0.1:8787` |
| **Freight Agent** | `freight-automation` | `:9223` | — | `http://127.0.0.1:8000` |

---

## 2. Common Operational Commands

```powershell
# Check Chrome :9227, pause gate, FB groups & lead counts
.\run_agent.bat status

# Verify Facebook login & checkpoint status
.\run_agent.bat check-login

# Launch / open Local Dashboard (http://127.0.0.1:8789)
.\open_dashboard.bat

# Open Chrome :9227 + Interactive Hermes chat (dump-truck-agent)
.\open_hermes.bat

# Pause / Resume live outbound sends
.\run_automation.bat pause
.\run_automation.bat resume

# Clear a 24h Facebook checkpoint cooldown (ONLY after resolving manually in Chrome :9227)
.\run_automation.bat clear-cooldown --force

# Re-sync Hermes profile, SOUL.md, SKILL.md & crons
powershell -ExecutionPolicy Bypass -File .\setup_dumptruck_crons.ps1 -ForceUpdate

# Run full automated test suite (42 tests)
.\.venv\Scripts\pytest.exe -v
```

---

## 3. Live Fixes Log (2026-12-14)
1. **Pause Guard Toast in Dashboard:** Clicking `Run Autopilot LIVE` or `Watch Messenger LIVE` while `data/PAUSE_AUTOMATION` exists now immediately returns an error toast instead of silently skipping, and action stderr logs directly to `data/dumptruck_live.log`.
2. **Virtualized Facebook `[aria-posinset]` Scraper:** Upgraded post extraction from `div[role="article"]`-only to incremental scroll harvesting across `[aria-posinset]` cards, ignoring `Comment by` cards and `/search/posts` pseudo-links, and extracting direct `/user/<uid>/` Messenger IDs and `set=pcb.<id>` permalinks.
3. **Group Noise Filter:** Added `is_relevant_dumptruck_group()` to exclude personal/anime/job-hiring/wing-van/lipat-bahay/mini-dump groups and prioritize high-signal Dump Truck Rental groups.
4. **Wing-Type Negation Fix:** Prevented `is_wing_type_text()` from triggering on negated phrases (`"not a wing van"`, `"hindi wing type"`) or scanning Qwen's `reason` string.
5. **Dedicated Qwen Key (`DumptruckAgentJohncel`):** Configured in local gitignored `.env` and `%LOCALAPPDATA%\hermes\profiles\dump-truck-agent\.env` (never stored in docs or git).

---

## Related Notes
- [[Dump Truck Agent - How It Works]]
- [[Rental Specs & Pricing Rules]]
- [[Facebook Groups & Lead Pipeline]]
- [[learned_playbook]]
