---
title: Rental Specs & Pricing Rules
tags:
  - dumptruck-agent
  - specs
  - pricing
  - negotiation
updated: 2026-12-14
status: active
---

# Rental Specs & Pricing Rules (`>= 18 CBM`, `10W`, No Wing Type, `<= ₱15,000`)

> [!important] Non-Negotiable Qualification Criteria
> - **Wheeler / Body Type:** **10-wheeler (`10W`) standard hydraulic dump truck ONLY** — **STRICTLY NO WING TYPE** (`wing van`, `wing-type`, `wingbody`, `closed van`, `aluminum van` are hard-rejected in both regex and LLM qualification).
> - **Capacity:** **18 CBM (`18bm`) and ABOVE (`>= 18 CBM`)** — e.g., `18 CBM`, `20 CBM`, `22 CBM`, `24 CBM`, `26 CBM`. Anything `< 18 CBM` (4W/6W/mini-dump/elf/6–17 CBM) is rejected.
> - **Target Price:** **`₱15,000 pababa` (`<= PHP 15,000`)**.
> - **Top Priority (Best Value):** **Bigger than 18 CBM (`> 18 CBM`, e.g., 20–26 CBM) at `<= ₱15,000`**!

---

## Lead Grading Tiers (`grade_rental_lead` in `dumptruck_agent.py`)

| Tier | Condition | Dashboard Badge | Agent Action |
|---|---|---|---|
| `tier1_best` | Capacity `> 18 CBM` AND rate `<= ₱15,000` | **Best Value (`>18 CBM <= ₱15k`)** (Green) | Top priority — collect complete specs & surface to boss |
| `on_target` | Capacity `>= 18 CBM` AND rate `<= ₱15,000` | **On Target (`<= ₱15k`)** (Blue) | Collect any missing specs (driver/diesel/units/garage) |
| `negotiate` | Effective rate `> ₱15,000` | **Above ₱15k — Negotiate** (Amber) | Keep in CSV & send **1 polite Taglish negotiation message** asking if they can go `₱15,000` or lower |
| `pending` | No PHP rate extracted yet | `Pending quote` | Ask via rotated Comment + Messenger DM |

*(Note: Monthly quotes in PH like `₱180,000/month` are normalized across 26 working days/month `~₱6,923/day` when checking against the `₱15,000/day` target so competitive monthly fleets are never mislabeled.)*

---

## Editable Configuration Files (No Code Changes Needed)
- **`rental_spec.txt`** — Edit project site/province, units needed, duration, or lease preference anytime; read dynamically by `dumptruck_llm.py`.
- **`inquiry_template.txt`** — Edit the 4 rotated Taglish/English `[COMMENT_1..4]` and `[DM_1..4]` templates anytime.
- **`groups.txt`** — Pin specific Facebook Group URLs or add `QUERY:` discovery lines.

---

## Related Notes
- [[Dump Truck Agent - How It Works]]
- [[learned_playbook]]
- [[Facebook Groups & Lead Pipeline]]
