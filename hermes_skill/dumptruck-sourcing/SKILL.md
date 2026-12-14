---
name: dumptruck-sourcing
description: Use when sourcing 18 CBM (18bm) dump trucks for rent across Facebook Groups and negotiating rates via Facebook Messenger.
version: 1.0.0
platforms: [windows]
metadata:
  hermes:
    tags: [facebook, facebook-groups, messenger, dumptruck, 18cbm, hauling, rental, philippines]
---

# Dump Truck Sourcing Skill (18 CBM Facebook Groups + Messenger)

Operates the local **18 CBM ("18bm") Dump Truck Rental** Facebook automation inside `C:/Users/User/Desktop/Dump Truck Agent` via dedicated Chrome CDP port **`9227`**.

## STRICT NON-NEGOTIABLE RULES
1. **Facebook-Only Outreach:** Operate strictly on `https://*.facebook.com` (Group comments + `https://www.facebook.com/messages/t/`). Never navigate to `messenger.com` directly.
2. **10-Wheeler >=18 CBM Standard Dump Truck & Target Price <= PHP 15,000:**
   - Qualify **10-wheeler (`10W`) standard dump trucks FOR RENT** with capacity **18 CBM and ABOVE (`>= 18 CBM`, e.g., 18, 20, 22, 24 CBM+)**. **Bigger than 18 CBM at `<= ₱15,000` is TOP PRIORITY!**
   - **Target Price: `₱15,000 pababa` (`<= PHP 15,000`)** — negotiate politely toward `<= ₱15,000` if quoted higher.
   - **STRICTLY NO WING TYPE:** Hard-reject wing van, wing-type, wingbody, and closed van trucks.
   - Also reject "LF / Looking For" renter posts, "For Sale Only", `< 18 CBM` / 4W / 6W trucks, hiring, and parts.
3. **Find & Message Workflow:** Discover groups (`discover-groups`), harvest matching `>= 18 CBM` 10W dump trucks (`search`), then immediately engage matched operators via Comment + Messenger DM (`engage` / `auto` / `dumptruck_jobs.py drive`) and negotiate in Messenger (`inbox`).
4. **Strict Messenger Allowlist:** `inbox` only replies to active leads in `dumptruck_shortlist.csv`. Never touch personal or unrelated Facebook chats.
5. **Workspace Fence:** Only operate inside `C:/Users/User/Desktop/Dump Truck Agent` and Chrome `:9227` (Dashboard `:8789`). Never touch Warehouse `:9225` or Freight `:9223`.
6. **Checkpoint & Login Gate:** Never bypass Facebook login, 2FA, CAPTCHAs, or checkpoints — stop immediately and tell the user to resolve them in Chrome `:9227`.
7. **Kill Switch:** Respect `data/PAUSE_AUTOMATION` — never run `--send` while paused unless the user explicitly asks to resume.

## Quick Commands (Run from project root)

```bash
bash ./run_agent.sh status
bash ./run_agent.sh launch
bash ./run_agent.sh check-login
bash ./run_agent.sh discover-groups --max-queries 5 --scrolls 3
bash ./run_agent.sh search --query "18 cbm dump truck for rent" --max-groups 5 --scrolls 3
bash ./run_agent.sh engage --mode both --limit 1
bash ./run_agent.sh engage --mode both --limit 2 --daily-cap 5 --delay 45 --send --yes
bash ./run_agent.sh inbox --limit 15
bash ./run_agent.sh reply --operator "Name" --message "..." --send
```

## Editable Configuration Files
- `rental_spec.txt` — Project requirements (location, duration, wet/dry lease preference, required quote fields).
- `inquiry_template.txt` — 4 rotated natural Taglish/English comment & Messenger DM variants.
- `groups.txt` — Custom Facebook Group URLs & discovery queries.
- `docs/learned_playbook.md` — Approved live reply rules.
