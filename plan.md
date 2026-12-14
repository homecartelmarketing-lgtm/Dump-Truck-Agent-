# Dump Truck Agent — Inline Implementation Plan

**Goal:** Build the complete **18 CBM Dump Truck Rental Facebook Groups + Messenger Automation Agent** in `C:\Users\User\Desktop\Dump Truck Agent` running on Hermes profile `dump-truck-agent` (`qwen3.8-flash`), Chrome CDP `:9227`, optional proxy bridge `:9228`, and local operations dashboard `:8789`.

**Spec:** `docs/specs/2026-12-14-dumptruck-agent-design.md`

**Global Constraints:**
- Ports strictly isolated: Chrome CDP `:9227`, Proxy Bridge `:9228`, Dashboard UI `:8789`. Never touch `:9223`, `:9225`, `:9226`, `:8787`, or `:8000`.
- Hermes profile `dump-truck-agent` using existing Qwen credentials (`qwen3.8-flash` / `alibaba-token-plan`) with `agy.EXE` fallback; never commit `.env` or secrets.
- Strict Facebook-only URL allowlist (`https://*.facebook.com`); never navigate to `messenger.com` directly; identify Messenger threads by numeric `/t/(\d+)`.
- Strict 18 CBM ("18bm" / "18 cbm" / "18 cubic") rental qualification: reject "for sale only", "looking for / LF" renters, tiny 4W/6W trucks without 18 CBM, parts/jobs.
- Comment + Messenger DM outreach with 4 rotated Taglish/English variants, claim-before-send dedupe, dry-run default (`--send --yes` for live), daily warm-up caps (`5/day`), and 24h halt on Facebook checkpoints/restrictions.
- Strict CSV thread allowlist for Messenger auto-replies (never reply to personal/unrelated FB chats).
- Strict TDD on every Python module: write failing tests first, verify RED, implement minimal clean code, verify GREEN + full suite.

## Review Focus
1. Corrupted `data/dumptruck_state.json` or stale/corrupt `data/facebook_9227.lock` after power loss must recover cleanly without crashing scheduled jobs.
2. 18 CBM post qualifier must distinguish real **18 CBM dump truck FOR RENT** posts from "LF / looking for 18cbm", "FOR SALE ONLY", and small "6cbm elf for rent" posts, including Taglish variations (`18bm`, `18cbm`, `18 cubic`, `pa-rent`, `available for hauling`).
3. Claim-before-send & thread allowlist must prevent double-commenting, double-DMing, or replying to non-shortlist personal Facebook chats.
4. PHP rental quote parser must cleanly extract daily, monthly, per-trip, and per-CBM PHP rates (`180k/month`, `P8,500/day`, `₱3,200 per trip`, `250/cbm`), driver/diesel inclusions (`with driver`, `bare`, `dry lease`, `wet lease`), and unit counts without confusing 18 CBM with PHP rates.
5. Facebook checkpoint / restriction detection must set a protected 24h `facebook_checkpoint` cooldown that `clear_cooldown_safe()` refuses to clear unless `force=True`.

---

### Task 1: Lock, Persistent State, and Loopback Proxy (`dumptruck_lock.py`, `dumptruck_state.py`, `dumptruck_proxy.py`)

**Files:**
- Create: `tests/test_lock_state_proxy.py`
- Create: `dumptruck_lock.py`
- Create: `dumptruck_state.py`
- Create: `dumptruck_proxy.py`

**Interfaces:**
- Produces:
  - `dumptruck_lock.cdp_lock(job_name, wait_seconds=0, lock_file=DEFAULT_LOCK_FILE, stale_seconds=1200)`
  - `dumptruck_lock.current_lock_owner(lock_file=DEFAULT_LOCK_FILE)`
  - `dumptruck_lock.pid_alive(pid)`
  - `dumptruck_state.load_state(state_path)`, `save_state(state, state_path)`, `set_cooldown(state, minutes, reason)`, `is_cooldown_active(state, now=None)`, `clear_cooldown_safe(state, force=False)`
  - `dumptruck_state.claim_post_engagement(state, post_key, mode)`, `is_post_claimed(state, post_key, mode)`
  - `dumptruck_state.daily_reply_count(state, tid, day)`, `record_reply_sent(state, tid, day)`, `daily_engage_count(state, day)`, `record_engage_sent(state, day)`
  - `dumptruck_state.append_transcript(state, entry, max_items=50)`, `flag_needs_human(state, item, max_items=100)`
  - `dumptruck_proxy.parse_proxy_url(raw)`, `build_chrome_proxy_flags(bridge_url)`, `ensure_proxy_bridge_running(...)`, `start_bridge_server(...)`

- [ ] **Step 1:** Write failing tests in `tests/test_lock_state_proxy.py`. Expected: FAIL (ModuleNotFoundError).
- [ ] **Step 2:** Implement `dumptruck_lock.py`, `dumptruck_state.py`, `dumptruck_proxy.py`.
- [ ] **Step 3:** Run `pytest tests/test_lock_state_proxy.py -v`. Expected: PASS.
- [ ] **Step 4:** Commit Task 1.

---

### Task 2: Facebook Safety Guardrails, 18 CBM Post Screening & Playbook (`dumptruck_safety.py`, `docs/learned_playbook.md`)

**Files:**
- Create: `tests/test_safety_and_playbook.py`
- Create: `dumptruck_safety.py`
- Create: `docs/learned_playbook.md`

**Interfaces:**
- Consumes: `dumptruck_state.is_cooldown_active`
- Produces:
  - `is_allowed_facebook_url(url) -> bool`
  - `normalize_fb_group_url(url) -> tuple[str, str]` (group_id_or_slug, canonical_url)
  - `normalize_fb_post_url(url) -> str`
  - `extract_messenger_thread_id(url) -> str`
  - `is_facebook_checkpoint_url(url, page_text="") -> bool`
  - `is_facebook_login_url(url, page_text="") -> bool`
  - `is_automation_paused(base_dir, state=None) -> tuple[bool, str]`
  - `heuristic_screen_post(text, group_name="") -> tuple[bool | None, str]`
  - `validate_outbound_comment(text) -> tuple[bool, str]`
  - `validate_outbound_reply(text, max_chars=900) -> tuple[bool, str]`
  - `is_ack_only(text) -> bool`, `is_ai_bot_message(text) -> bool`, `has_media_attachment(attachments, text="") -> bool`
  - `is_duplicate_operator(a, b) -> bool`
  - `load_approved_rules(playbook_path)`, `append_pending_proposal(title, rules, evidence, playbook_path)`

- [ ] **Step 1:** Write failing tests in `tests/test_safety_and_playbook.py`. Expected: FAIL.
- [ ] **Step 2:** Implement `dumptruck_safety.py` and `docs/learned_playbook.md`.
- [ ] **Step 3:** Run `pytest tests/test_safety_and_playbook.py -v`. Expected: PASS.
- [ ] **Step 4:** Commit Task 2.

---

### Task 3: Qwen LLM Client, Quote Parser & Taglish Reply Drafter (`dumptruck_llm.py`)

**Files:**
- Create: `tests/test_llm_client.py`
- Create: `dumptruck_llm.py`

**Interfaces:**
- Consumes: `dumptruck_safety.validate_outbound_reply`, `dumptruck_safety.validate_outbound_comment`, `dumptruck_safety.load_approved_rules`
- Produces:
  - `load_qwen_credentials(env_path=None) -> tuple[str, str]`
  - `load_rental_spec(spec_path=None) -> str`
  - `load_inquiry_templates(template_path=None) -> dict[str, list[str]]`
  - `pick_rotated_template(kind, index, template_path=None, context=None) -> str`
  - `extract_quote_regex(text) -> dict[str, str]`
  - `extract_quote_from_text(text, backend="qwen", ...) -> dict[str, str]`
  - `qualify_post(post, backend="qwen", ...) -> dict[str, Any]`
  - `draft_messenger_reply(lead_row, messages, missing_fields, backend="qwen", ...) -> dict[str, Any]`
  - `draft_initial_outreach(lead_row, mode="both", variant_index=0, backend="qwen", use_llm=True, ...) -> dict[str, str]`

- [ ] **Step 1:** Write failing tests in `tests/test_llm_client.py`. Expected: FAIL.
- [ ] **Step 2:** Implement `dumptruck_llm.py`.
- [ ] **Step 3:** Run `pytest tests/test_llm_client.py -v`. Expected: PASS.
- [ ] **Step 4:** Commit Task 3.

---

### Task 4: Facebook Groups & Messenger Chrome CDP `:9227` Engine (`dumptruck_agent.py`)

**Files:**
- Create: `tests/test_facebook_agent_and_csv.py`
- Create: `dumptruck_agent.py`

**Interfaces:**
- Consumes: `dumptruck_lock`, `dumptruck_state`, `dumptruck_proxy`, `dumptruck_safety`, `dumptruck_llm`
- Produces:
  - CSV helpers: `GROUP_FIELDS`, `LEAD_FIELDS`, `load_groups_csv`, `save_groups_csv`, `merge_groups`, `load_leads_csv`, `save_leads_csv`, `merge_lead`, `load_seed_groups_and_queries`
  - Matchers & quote merge: `match_thread_to_lead`, `apply_extracted_quote`, `missing_quote_fields`
  - Chrome CDP `:9227`: `CDPSession`, `ensure_chrome_online`, `run_launch`, `run_status`, `run_check_login`
  - Facebook Workflows: `run_discover_groups`, `run_search`, `run_engage`, `run_inbox`, `run_reply`, `run_auto`
  - CLI `main()`

- [ ] **Step 1:** Write failing tests in `tests/test_facebook_agent_and_csv.py`. Expected: FAIL.
- [ ] **Step 2:** Implement `dumptruck_agent.py`.
- [ ] **Step 3:** Run `pytest tests/test_facebook_agent_and_csv.py -v`. Expected: PASS.
- [ ] **Step 4:** Commit Task 4.

---

### Task 5: Autopilot Jobs, Watchdog & Launchers (`dumptruck_jobs.py`, `run_agent.*`, `run_automation.bat`, `open_hermes.bat`, `setup_new_pc.bat`)

**Files:**
- Create: `tests/test_jobs_and_autopilot.py`
- Create: `dumptruck_jobs.py`
- Create: `run_agent.bat`, `run_agent.sh`, `run_automation.bat`, `open_hermes.bat`, `open_dashboard.bat`, `start_dumptruck_agent.bat`, `setup_new_pc.bat`

**Interfaces:**
- Consumes: `dumptruck_agent`, `dumptruck_lock`, `dumptruck_state`, `dumptruck_safety`, `dumptruck_llm`
- Produces:
  - `dumptruck_jobs.run_watchdog(base_dir, port=9227)`
  - `dumptruck_jobs.run_drive(args)` (discover top-up -> search top-up -> capped comment+DM engage -> write `data/drive_status.json`)
  - CLI subcommands: `discover`, `harvest`, `engage`, `watch`, `drive`, `watchdog`

- [ ] **Step 1:** Write failing tests in `tests/test_jobs_and_autopilot.py`. Expected: FAIL.
- [ ] **Step 2:** Implement `dumptruck_jobs.py` and launcher `.bat`/`.sh` files.
- [ ] **Step 3:** Run `pytest tests/test_jobs_and_autopilot.py -v`. Expected: PASS.
- [ ] **Step 4:** Commit Task 5.

---

### Task 6: Local Operations Dashboard Server & UI (`dumptruck_ui.py`, `ui/index.html`, `ui/styles.css`, `ui/app.js`)

**Files:**
- Create: `tests/test_dumptruck_ui.py`
- Create: `dumptruck_ui.py`
- Create: `ui/index.html`, `ui/styles.css`, `ui/app.js`

**Interfaces:**
- Consumes: `dumptruck_agent`, `dumptruck_jobs`, `dumptruck_proxy`, `dumptruck_safety`, `dumptruck_state`
- Produces:
  - `dumptruck_ui.build_dashboard_state(base_dir, ...)`
  - `dumptruck_ui.create_server(host='127.0.0.1', port=8789, ...)`
  - Endpoints: `GET /api/state`, `POST /api/pause`, `POST /api/resume`, `POST /api/clear-cooldown`, `POST /api/action` (`launch`, `discover`, `search`, `drive_dry`, `drive_live`, `inbox_dry`, `inbox_live`, `watchdog`), `POST /api/playbook/approve`, `POST /api/groups/add`, `GET /` (serves `ui/`)

- [ ] **Step 1:** Write failing tests in `tests/test_dumptruck_ui.py`. Expected: FAIL.
- [ ] **Step 2:** Implement `dumptruck_ui.py` and `ui/` files.
- [ ] **Step 3:** Run `pytest tests/test_dumptruck_ui.py -v`. Expected: PASS.
- [ ] **Step 4:** Commit Task 6.

---

### Task 7: Hermes Profile (`dump-truck-agent`), Skill, Docs, Cron Registration & Final Verification

**Files:**
- Create: `AGENTS.md`, `README.md`, `RUNBOOK.md`
- Create: `hermes_skill/dumptruck-sourcing/SKILL.md`
- Create: `setup_dumptruck_crons.ps1`, `remove_dumptruck_crons.ps1`
- Configure: `%LOCALAPPDATA%\hermes\profiles\dump-truck-agent\` (`config.yaml`, `SOUL.md`, `memories/MEMORY.md`, `memories/USER.md`, `skills/dumptruck-sourcing/SKILL.md`, `.env` copied locally from existing Hermes profile, cron jobs registered)
- Initialize safe `data/PAUSE_AUTOMATION` + empty seed CSV headers (`facebook_groups.csv`, `dumptruck_shortlist.csv`)

- [ ] **Step 1:** Write `AGENTS.md`, `README.md`, `RUNBOOK.md`, `hermes_skill/dumptruck-sourcing/SKILL.md`, `setup_dumptruck_crons.ps1`, `remove_dumptruck_crons.ps1`.
- [ ] **Step 2:** Run `setup_dumptruck_crons.ps1` and verify `hermes -p dump-truck-agent cron list` + `dumptruck_jobs.py watchdog`.
- [ ] **Step 3:** Run full `pytest -v` across entire suite.
- [ ] **Step 4:** Commit Task 7, run fresh-context whole-branch code review (`invoke_subagent`), fix any Critical/Important findings via RED→GREEN TDD, clean up `.superpowers/`, and report final summary.
