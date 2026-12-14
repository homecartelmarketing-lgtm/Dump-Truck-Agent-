# AGENTS.md — Dump Truck Agent Operating Guide (Auto-Loaded by Hermes)

When the user asks you to **find 18 CBM ("18bm") dump trucks for rent across Facebook Groups**, **discover dump truck Facebook groups**, **comment on matching group posts & send Facebook Messenger DMs**, **check Facebook Messenger replies / extract PHP rates**, or **report the shortlist**, execute the exact commands below from the `Dump Truck Agent` project root directory. Do NOT invent new scripts or guess Facebook selectors.

## NON-NEGOTIABLE SAFETY & SOURCING RULES
1. **FACEBOOK-ONLY MESSAGING:** Strictly `https://*.facebook.com` only (Facebook Groups + `https://www.facebook.com/messages/t/`). NEVER navigate to `messenger.com` directly, and NEVER send external/WhatsApp/Telegram links.
2. **STRICT TRUCK & TARGET PRICE FILTER:** Only qualify **10-wheeler (`10W`) standard dump trucks FOR RENT** with capacity **18 CBM and ABOVE (`>= 18 CBM` — 18bm, 20cbm, 22cbm, 24cbm+)**. **Bigger than 18 CBM at `<= ₱15,000` is TOP PRIORITY (Best Value)!** **TARGET PRICE: `₱15,000 pababa` (`<= PHP 15,000`)** — if an operator quotes above ₱15k, keep them in CSV and politely negotiate down once toward `<= ₱15,000`. **STRICTLY NO WING TYPE** (hard-reject wing van, wing-type, wingbody, closed van). Also reject "LF / Looking For" renter posts, "For Sale Only", `< 18 CBM` / 4W / 6W trucks, driver job ads, and spare parts.
3. **FIND -> MESSAGE WORKFLOW:** Once matching `>= 18 CBM` 10W standard dump trucks are found (`discover-groups` -> `search`), run `engage` (or one-step `auto` / `dumptruck_jobs.py drive`) to comment on the group post + send Facebook Messenger DM, then `inbox` to track replies and negotiate toward `<= ₱15,000`.
4. **STRICT MESSENGER ALLOWLIST:** `inbox` ONLY auto-replies to threads matched to `dumptruck_shortlist.csv`. NEVER message or auto-reply to personal/family/unrelated Facebook chats.
5. **WORKSPACE & BROWSER FENCE:** Operate ONLY inside `C:/Users/User/Desktop/Dump Truck Agent`, Hermes profile `dump-truck-agent`, and Chrome CDP port **`9227`** (Dashboard `:8789`). NEVER touch `Warehouse Agent` (`:9225`, `:8787`) or `FreightAgent` (`:9223`, `:8000`).
6. **CHECKPOINT / LOGIN STOP GATE:** Never bypass Facebook login walls, 2FA, CAPTCHAs, or checkpoints — stop immediately and instruct the user to resolve them manually in Chrome `:9227`.
7. **KILL SWITCH:** If `data/PAUSE_AUTOMATION` exists, do NOT run live `--send` commands unless the user explicitly asks to resume/remove the pause file first.

## EXACT COMMANDS (Use `bash ./run_agent.sh` in Hermes git-bash)

```bash
# 1. Check Chrome CDP (:9227), Facebook Groups & 18 CBM shortlist status (always run first)
bash ./run_agent.sh status

# 2. Launch dedicated Facebook Chrome (:9227) if offline
bash ./run_agent.sh launch

# 3. Verify Facebook login & checkpoint health
bash ./run_agent.sh check-login

# 4. Discover ALL PH dump truck Facebook Groups (Search + Joined + groups.txt -> facebook_groups.csv)
bash ./run_agent.sh discover-groups --max-queries 5 --scrolls 3

# 5. Search ALL discovered FB Groups + global posts for 18 CBM dump trucks for rent
bash ./run_agent.sh search --query "18 cbm dump truck for rent" --max-groups 5 --scrolls 3

# 6. Dry-run outreach (previews/fills rotated Taglish comment + Messenger DM; does NOT send)
bash ./run_agent.sh engage --mode both --limit 1

# 7. Live Comment + Messenger DM outreach (ONLY after explicit user confirmation; max 2-5/day)
bash ./run_agent.sh engage --mode both --limit 2 --daily-cap 5 --delay 45 --send --yes

# 8. ONE-STEP AUTOPILOT (discover -> search top-up -> capped Comment + DM)
"./.venv/Scripts/python.exe" dumptruck_jobs.py drive --send --min-pending 5 --batch 2 --daily-cap 5 --delay 45

# 9. Watch Facebook Messenger inbox, extract PHP rates & draft/send validated replies (add --send for live)
bash ./run_agent.sh inbox --limit 15

# 10. Send one validated manual follow-up in Facebook Messenger
bash ./run_agent.sh reply --operator "Operator Name" --message "..." --send

# 11. Refresh health watchdog snapshot -> data/watchdog_status.json
"./.venv/Scripts/python.exe" dumptruck_jobs.py watchdog
```

## KEY PROJECT FILES
- `rental_spec.txt` — Editable 18 CBM project rental requirements (location, duration, wet/dry lease, required quote items).
- `inquiry_template.txt` — Editable 4-variant rotated Taglish/English Facebook Group comment & Messenger DM templates.
- `groups.txt` — Editable seed Facebook Group URLs and discovery `QUERY:` lines.
- `facebook_groups.csv` — Master discovered/joined/curated Facebook Groups directory.
- `dumptruck_shortlist.csv` — Master 18 CBM dump truck rental pipeline & PHP quote comparison sheet.
- `docs/learned_playbook.md` — `### Approved Rules` & `### Pending Human Review`.
- `data/dumptruck_live.log` — Background execution log.
- `data/dumptruck_state.json` — Claimed posts, thread IDs, daily caps, `needs_human` escalations, transcripts, and cooldowns.
