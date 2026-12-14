# Dump Truck Agent — Operational Runbook

## 1. Daily Operating Flow
1. **Check Health:** Run `bash ./run_agent.sh status` (or open `http://127.0.0.1:8789`).
2. **Ensure Facebook Session Active:** If Chrome `:9227` is offline, run `bash ./run_agent.sh launch` and sign in to Facebook once. Run `bash ./run_agent.sh check-login` to confirm.
3. **Discover All Groups:** Run `bash ./run_agent.sh discover-groups --max-queries 5 --scrolls 3` to populate `facebook_groups.csv` from Joined Groups + Facebook Group Search + `groups.txt`.
4. **Harvest >=18 CBM 10-Wheeler Rental Leads:** Run `bash ./run_agent.sh search --query "10 wheeler 18 cbm dump truck for rent" --max-groups 5 --scrolls 3`. The agent scans both global Facebook Group posts and individual groups round-robin, screening strictly for **10-wheeler standard dump trucks FOR RENT with capacity `>= 18 CBM` (bigger than 18 CBM at `<= ₱15,000` is top priority; strictly NO wing type / wing van)**.
5. **Communicate (Comment + Messenger DM):**
   - Dry-run first: `bash ./run_agent.sh engage --mode both --limit 1`
   - Live send: `bash ./run_agent.sh engage --mode both --limit 2 --daily-cap 5 --delay 45 --send --yes`
6. **Watch Messenger Replies & Parse PHP Quotes:**
   - Dry-run: `bash ./run_agent.sh inbox --limit 15`
   - Live validated replies: `bash ./run_agent.sh inbox --limit 15 --send`

## 2. Facebook Safety & Anti-Ban Rules
- **Warm-Up Caps:** Keep `--daily-cap 5` during week 1 (max 2 new operators per hourly cycle, 45s+ jitter delay).
- **Zero Copy-Paste Spam:** Always keep at least 4 distinct variants in `inquiry_template.txt`.
- **Claim-Before-Send:** `dumptruck_state.json` records `(post_url, channel)` BEFORE typing/submitting so retries never double-comment or double-DM.
- **Strict Messenger Allowlist:** Personal/unrelated Messenger threads are skipped automatically — only leads tracked in `dumptruck_shortlist.csv` receive automated replies.
- **Checkpoint Recovery:** If Facebook shows a checkpoint, CAPTCHA, or temporary block, automation immediately sets a 24h `facebook_checkpoint` cooldown. Resolve it manually in Chrome `:9227`, wait until stable, then clear via `.\run_automation.bat clear-cooldown --force`.

## 3. Kill Switch
- **Pause immediately:** Create `data/PAUSE_AUTOMATION` or click **Pause Sends** in `http://127.0.0.1:8789`.
- **Resume:** Delete `data/PAUSE_AUTOMATION` or click **Resume Sends** in `http://127.0.0.1:8789`.
