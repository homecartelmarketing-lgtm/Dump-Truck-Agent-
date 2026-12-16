"""WhatsApp Web outreach sidecar for Dump Truck shortlist leads (no paid API).

Reads `dumptruck_shortlist.csv` read-only, normalizes PH mobile numbers,
generates unique Taglish inquiries via Qwen (or fallback variants) using
`docs/Qwen Outreach Instructions.md` + `rental_spec.txt`, sends via a
persistent Playwright Chromium profile on `https://web.whatsapp.com`, and
optionally watches matching chats for incoming replies.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from playwright.sync_api import (
    BrowserContext,
    Error as PWError,
    Page,
    TimeoutError as PWTimeout,
    sync_playwright,
)

ROOT = Path(__file__).resolve().parent
CSV_PATH = ROOT / "dumptruck_shortlist.csv"
ENV_PATH = ROOT / ".env"
INSTRUCTIONS_PATH = ROOT / "docs" / "Qwen Outreach Instructions.md"
SPEC_PATH = ROOT / "rental_spec.txt"
PROFILE_DIR = ROOT / "wa-profile"
DATA_DIR = ROOT / "data"
STATE_PATH = DATA_DIR / "wa_state.json"
GOOGLE_LEADS_CSV = DATA_DIR / "google_leads.csv"

WA_URL = "https://web.whatsapp.com"
PH_MOBILE_RE = re.compile(r"(?:\+?63|0)?9\d{9}\b")

STEALTH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--disable-infobars",
    "--disable-dev-shm-usage",
    "--no-first-run",
    "--no-default-browser-check",
]

STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
"""

# Selectors across recent WhatsApp Web builds.
LOGGED_IN_SELS = (
    '#pane-side',
    '[data-testid="chat-list-search"]',
    'div[aria-label="Chat list"]',
    '[data-tab="3"][role="textbox"]',
    'input[aria-label="Search or start a new chat"]',
)
SEARCH_SELS = (
    'input[aria-label="Search or start a new chat"]',
    '[data-tab="3"][role="textbox"]',
    'div[contenteditable="true"][data-tab="3"]',
)
INCOMING_MSG_JS = """
() => {
  const main = document.querySelector('#main');
  if (!main) return [];
  const out = [];
  for (const el of main.querySelectorAll('[data-id]')) {
    const pre = el.querySelector('[data-pre-plain-text]');
    if (!pre) continue;
    const isOut = el.classList.contains('message-out')
      || !!el.querySelector('[data-icon="tail-out"], [data-icon*="check" i], [aria-label*="Delivered" i], [aria-label*="Read" i], [aria-label*="Sent" i]');
    if (isOut) continue;
    const body = el.querySelector('.copyable-text, [data-testid="msg-text"], span.selectable-text');
    const txt = ((body && body.innerText) || el.innerText || '').trim();
    if (txt) out.push(txt);
  }
  return out;
}
"""
QR_SELS = (
    'canvas[aria-label*="Scan" i]',
    '[data-testid="qrcode"]',
    '[data-testid="link-device-qrcode-alt-linking-tc"]',
    'div[data-ref]',
    'text="Scan to log in"',
)
COMPOSE_SELS = (
    'footer div[contenteditable="true"][role="textbox"]',
    'div[contenteditable="true"][data-tab="10"]',
    'div[aria-label="Type a message"][contenteditable="true"]',
)
SEND_BTN_SELS = (
    'button[aria-label="Send"]',
    'span[data-icon="wds-ic-send-filled"]',
    'span[data-icon="send"]',
    '[data-testid="send"]',
)
INVALID_POPUP_HINTS = (
    "phone number shared via url is invalid",
    "isn't on whatsapp",
    "not on whatsapp",
    "invalid phone number",
)
OK_BTN_SELS = (
    'div[role="dialog"] button:has-text("OK")',
    'button:has-text("OK")',
)


# ------------------------------------------------------------------ env & state


def load_env(path: Path = ENV_PATH) -> dict[str, str]:
    vals: dict[str, str] = {}
    if not path.exists():
        return vals
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        vals[k.strip()] = v.strip().strip('"').strip("'")
    return vals


def env_get(env: dict[str, str], key: str, default: str = "") -> str:
    return os.environ.get(key) or env.get(key) or default


def load_state(path: Path = STATE_PATH) -> dict:
    if not path.exists():
        return {"leads": {}, "daily_sent": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("leads", {})
            data.setdefault("daily_sent", {})
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"leads": {}, "daily_sent": {}}


def save_state(state: dict, path: Path = STATE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def today_key() -> str:
    return datetime.now().strftime("%Y-%m-%d")


# ------------------------------------------------------------------ phone utils


def normalize_ph_mobile(raw: str) -> str | None:
    """Normalize a PH mobile string to `639XXXXXXXXX`, or None if invalid."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 11 and digits.startswith("09"):
        norm = "63" + digits[1:]
    elif len(digits) == 12 and digits.startswith("639"):
        norm = digits
    elif len(digits) == 10 and digits.startswith("9"):
        norm = "63" + digits
    else:
        return None
    if len(set(norm[3:])) <= 2:
        return None
    return norm


def extract_phones_from_row(row: dict[str, str]) -> list[str]:
    """Return unique normalized PH mobile numbers from Phone_Number + Post_Snippet."""
    found: list[str] = []
    seen: set[str] = set()
    for field in (row.get("Phone_Number") or "", row.get("Post_Snippet") or ""):
        # Collapse spaces/dashes inside digit runs before regex matching.
        compact = re.sub(r"(?<=\d)[\s\-().]+(?=\d)", "", field)
        for m in PH_MOBILE_RE.findall(compact):
            norm = normalize_ph_mobile(m)
            if norm and norm not in seen:
                seen.add(norm)
                found.append(norm)
    return found


def load_leads(csv_path: Path = CSV_PATH,
               google_csv_path: Path = GOOGLE_LEADS_CSV) -> list[dict]:
    leads: list[dict] = []
    seen_phones: set[str] = set()

    if csv_path.exists():
        with csv_path.open(newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                phones = [p for p in extract_phones_from_row(row) if p not in seen_phones]
                if not phones:
                    continue
                seen_phones.update(phones)
                leads.append({
                    "rank": (row.get("Rank") or "").strip(),
                    "operator_name": (row.get("Operator_Name") or "").strip(),
                    "truck_type": (row.get("Truck_Type") or "").strip(),
                    "capacity_cbm": (row.get("Truck_Capacity_CBM") or "").strip(),
                    "unit_count": (row.get("Unit_Count") or "").strip(),
                    "location": (row.get("Location") or "").strip(),
                    "dm_status": (row.get("DM_Status") or "").strip(),
                    "outreach_status": (row.get("Outreach_Status") or "").strip(),
                    "post_snippet": (row.get("Post_Snippet") or "").strip(),
                    "phones": phones,
                })

    if google_csv_path.exists():
        with google_csv_path.open(newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                raw_mobs = [normalize_ph_mobile(x) for x in (row.get("Mobile_639") or "").split(";")]
                phones = [p for p in raw_mobs if p and p not in seen_phones]
                if not phones:
                    phones = [p for p in extract_phones_from_row(row) if p not in seen_phones]
                if not phones:
                    continue
                seen_phones.update(phones)
                leads.append({
                    "rank": f"G{row.get('Rank') or ''}".strip(),
                    "operator_name": (row.get("Operator_Name") or "").strip(),
                    "truck_type": (row.get("Category") or "Dump Truck Rental").strip(),
                    "capacity_cbm": "",
                    "unit_count": "",
                    "location": (row.get("Location") or row.get("Address") or "Philippines").strip(),
                    "dm_status": "GoogleMaps",
                    "outreach_status": "Pending",
                    "post_snippet": f"Google Maps PH: {row.get('Category', '')} at {row.get('Address', '')}",
                    "phones": phones,
                })
    return leads


def lead_priority(lead: dict) -> tuple[int, int]:
    """Send first to FB Restricted/Failed/Pending, then GoogleMaps, then FB Sent."""
    dm = lead.get("dm_status", "").lower()
    order = {"restricted": 0, "failed": 1, "pending": 2, "googlemaps": 3, "": 4, "sent": 5}
    raw_rank = re.sub(r"\D", "", str(lead.get("rank") or ""))
    try:
        rank = int(raw_rank or 9999)
    except ValueError:
        rank = 9999
    return (order.get(dm, 4), rank)


# ------------------------------------------------------------------ LLM / copy


def _read_snippet(path: Path, max_chars: int = 3500) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8")[:max_chars]


def _qwen_chat(env: dict[str, str], messages: list[dict[str, str]],
               temperature: float = 0.85, max_tokens: int = 240) -> str | None:
    api_key = env_get(env, "ALIBABA_TOKEN_PLAN_API_KEY") or env_get(env, "DASHSCOPE_API_KEY")
    if not api_key:
        return None
    base_url = env_get(
        env,
        "ALIBABA_TOKEN_PLAN_BASE_URL",
        "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
    ).rstrip("/")
    model = env_get(env, "DUMPTRUCK_QWEN_MODEL", "qwen3.8-flash")

    payload = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }).encode("utf-8")
    for attempt in range(2):
        req = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = data["choices"][0]["message"]["content"].strip()
            return re.sub(r"\s+", " ", text).strip()
        except (OSError, urllib.error.URLError, TimeoutError, KeyError, IndexError, json.JSONDecodeError):
            if attempt == 0:
                time.sleep(1.0)
                continue
            return None
    return None


def _fallback_inquiry(lead: dict) -> str:
    name = (lead.get("operator_name") or "").split()[0] if lead.get("operator_name") else ""
    greeting = random.choice([f"Hi {name},", f"Hello po {name},", "Good day po,", "Hi sir/ma'am,"]).strip()
    unit = lead.get("truck_type") or "10-wheeler dump truck"
    cbm = f" ({lead['capacity_cbm']} CBM)" if lead.get("capacity_cbm") else " (18 CBM pataas)"
    loc = f" sa {lead['location']}" if lead.get("location") and "implied" not in lead["location"].lower() else ""
    options = [
        f"{greeting} ask lang po if available pa yung {unit}{cbm} niyo{loc} for rent? Pwede po pa-share ng daily or monthly rate at kung kasama driver/diesel? Salamat po!",
        f"{greeting} nakita po namin yung listing niyo para sa {unit}{cbm}{loc}. Available pa po ba units niyo at magkano po best rate niyo (with or without driver/fuel)?",
        f"{greeting} mag-inquire lang po sa {unit} rental niyo{loc} (hanap po namin 18 CBM+ standard dump truck, hindi wing type). Magkano po rate per day/month at ilang units available?",
    ]
    return random.choice(options)


def generate_initial_message(env: dict[str, str], lead: dict,
                             recent_msgs: list[str]) -> tuple[str, str]:
    instructions = _read_snippet(INSTRUCTIONS_PATH, 3200)
    spec = _read_snippet(SPEC_PATH, 1500)
    avoid = "\n".join(f"- {m[:160]}" for m in recent_msgs[-8:]) or "(none yet)"

    sys_prompt = (
        "You write ONE short, natural Filipino/Taglish WhatsApp cold inquiry to a dump truck rental operator.\n"
        "Follow these rules:\n"
        "- Looking for a 10-wheeler standard dump truck FOR RENT (>= 18 CBM, NOT wing type).\n"
        "- DO NOT mention 15k or PHP 15,000 in this FIRST cold message — ask naturally for availability and their daily/monthly/per-trip rate first.\n"
        "- Reference real details from the operator post (name, truck model/CBM, or location).\n"
        "- Keep it 2-3 short sentences (110-280 chars), plain text only (no markdown, no bullet lists, no URLs, no phone numbers).\n"
        "- Never repeat an opening or sentence pattern from recent messages.\n\n"
        f"OUTREACH GUIDE:\n{instructions}\n\nSPECS:\n{spec}"
    )
    user_prompt = (
        f"Operator: {lead.get('operator_name')}\n"
        f"Truck: {lead.get('truck_type')} | CBM: {lead.get('capacity_cbm') or 'unspecified'} | Units: {lead.get('unit_count') or '?'}\n"
        f"Location: {lead.get('location')}\n"
        f"Post snippet: {lead.get('post_snippet', '')[:400]}\n\n"
        f"Recent messages to NOT repeat:\n{avoid}\n\n"
        "Write only the WhatsApp message text."
    )
    msg = _qwen_chat(env, [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_prompt},
    ])
    if msg:
        return msg.strip('"').strip(), "qwen"
    return _fallback_inquiry(lead), "template"


def generate_reply_message(env: dict[str, str], lead_record: dict,
                           incoming_text: str) -> str | None:
    instructions = _read_snippet(INSTRUCTIONS_PATH, 3000)
    spec = _read_snippet(SPEC_PATH, 1500)
    history = lead_record.get("history", [])[-6:]
    convo = "\n".join(f"{h['role'].upper()}: {h['text']}" for h in history)

    sys_prompt = (
        "You are a polite Filipino procurement staff replying on WhatsApp to a dump truck operator.\n"
        "Goal: confirm standard 10W dump truck (NOT wing type), capacity >= 18 CBM, PHP rate, driver/diesel inclusion, unit count, and garage location.\n"
        "If they quoted above PHP 15,000, politely negotiate ONCE if they can do PHP 15,000 or lower.\n"
        "Keep reply 1-3 short plain-text sentences in Taglish. No markdown, no links, no invented site details.\n\n"
        f"OUTREACH GUIDE:\n{instructions}\n\nSPECS:\n{spec}"
    )
    user_prompt = (
        f"Operator: {lead_record.get('operator_name')} ({lead_record.get('phone')})\n"
        f"History:\n{convo}\n\n"
        f"Latest operator message:\n{incoming_text}\n\n"
        "Write only the next WhatsApp reply."
    )
    return _qwen_chat(env, [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_prompt},
    ], temperature=0.65, max_tokens=200)


# ------------------------------------------------------------------ browser


def _parse_proxy(proxy_url: str) -> dict | None:
    if not proxy_url:
        return None
    u = urllib.parse.urlparse(proxy_url)
    if not u.scheme or not u.hostname:
        return None
    out = {"server": f"{u.scheme}://{u.hostname}" + (f":{u.port}" if u.port else "")}
    if u.username:
        out["username"] = urllib.parse.unquote(u.username)
    if u.password:
        out["password"] = urllib.parse.unquote(u.password)
    return out


def _profile_holders(profile_dir: Path) -> list[int]:
    if sys.platform != "win32":
        return []
    needle = str(profile_dir.resolve()).lower()
    script = ("Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
              "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress")
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        data = json.loads((done.stdout or "").strip() or "[]")
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return []
    if isinstance(data, dict):
        data = [data]
    pids: list[int] = []
    for row in data:
        if needle in (row.get("CommandLine") or "").lower():
            try:
                pids.append(int(row["ProcessId"]))
            except (KeyError, TypeError, ValueError):
                pass
    return pids


def _reclaim_profile(profile_dir: Path) -> int:
    pids = _profile_holders(profile_dir)
    for pid in pids:
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                           capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            pass
    deadline = time.time() + 4.0
    while time.time() < deadline:
        if not _profile_holders(profile_dir):
            return len(pids)
        time.sleep(0.3)
    return len(pids)


@contextmanager
def wa_browser(env: dict[str, str], headless: bool = False) -> Iterator[BrowserContext]:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    proxy = _parse_proxy(env_get(env, "DUMPTRUCK_PROXY_URL"))

    with sync_playwright() as p:
        kwargs: dict = {
            "user_data_dir": str(PROFILE_DIR),
            "headless": headless,
            "channel": "chrome",
            "args": STEALTH_ARGS,
            "ignore_default_args": ["--enable-automation", "--no-sandbox"],
        }
        if proxy:
            kwargs["proxy"] = proxy

        try:
            ctx = p.chromium.launch_persistent_context(**kwargs)
        except PWError as exc:
            text = str(exc).lower()
            if ("existing browser session" in text or "already in use" in text
                    or "exitcode=21" in text or _profile_holders(PROFILE_DIR)):
                _reclaim_profile(PROFILE_DIR)
                ctx = p.chromium.launch_persistent_context(**kwargs)
            elif "channel" in kwargs:
                kwargs.pop("channel")
                ctx = p.chromium.launch_persistent_context(**kwargs)
            else:
                raise

        try:
            ctx.add_init_script(STEALTH_JS)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(20000)
            page.set_default_navigation_timeout(45000)
            if proxy and proxy.get("username"):
                try:
                    page.goto("https://api.ipify.org", wait_until="domcontentloaded", timeout=12000)
                except (PWTimeout, PWError):
                    pass
            yield ctx
        finally:
            try:
                ctx.close()
            except PWError:
                pass


# ------------------------------------------------------------------ WhatsApp Web


def _any_visible(page: Page, selectors: tuple[str, ...], timeout_ms: int = 800) -> str | None:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=timeout_ms):
                return sel
        except (PWTimeout, PWError):
            continue
    return None


def wait_for_wa_ready(page: Page, wait_qr_seconds: int = 0) -> bool:
    """True when WhatsApp Web chat list is mounted; optionally wait for QR scan."""
    page.goto(WA_URL, wait_until="domcontentloaded", timeout=45000)
    deadline = time.time() + max(45, wait_qr_seconds)
    qr_noted = False
    while time.time() < deadline:
        if _any_visible(page, LOGGED_IN_SELS, timeout_ms=700):
            return True
        if not qr_noted and _any_visible(page, QR_SELS, timeout_ms=500):
            qr_noted = True
            if wait_qr_seconds <= 0:
                return False
            print("  QR code visible — scan with WhatsApp (Linked Devices) on your phone...")
        page.wait_for_timeout(1200)
    return bool(_any_visible(page, LOGGED_IN_SELS, timeout_ms=1000))


def _popup_invalid_number(page: Page) -> bool:
    try:
        body = page.locator("body").inner_text(timeout=1500).lower()
    except (PWTimeout, PWError):
        return False
    return any(hint in body for hint in INVALID_POPUP_HINTS)


def send_wa_message(page: Page, phone: str, text: str) -> tuple[str, str]:
    """Send one message via `web.whatsapp.com/send`. Returns (status, detail)."""
    target_url = f"{WA_URL}/send?phone={phone}&text={urllib.parse.quote(text)}"
    page.goto(target_url, wait_until="domcontentloaded", timeout=45000)

    deadline = time.time() + 35
    compose_sel: str | None = None
    while time.time() < deadline:
        if _popup_invalid_number(page):
            for ok_sel in OK_BTN_SELS:
                try:
                    btn = page.locator(ok_sel).first
                    if btn.is_visible(timeout=600):
                        btn.click(timeout=2000)
                        break
                except (PWTimeout, PWError):
                    pass
            return "not_on_wa", "phone number not registered on WhatsApp"

        compose_sel = _any_visible(page, COMPOSE_SELS, timeout_ms=600)
        if compose_sel:
            break

        if _any_visible(page, QR_SELS, timeout_ms=400):
            return "logged_out", "WhatsApp Web asked for QR login"

        page.wait_for_timeout(900)

    if not compose_sel:
        return "failed", "compose box never mounted"

    box = page.locator(compose_sel).first
    box.click()
    page.wait_for_timeout(random.randint(600, 1400))

    # Prefer clicking Send; fall back to pressing Enter inside the focused box.
    sent = False
    for sel in SEND_BTN_SELS:
        try:
            btn = page.locator(sel).first
            if btn.is_visible(timeout=1200):
                btn.click(timeout=3000)
                sent = True
                break
        except (PWTimeout, PWError):
            continue
    if not sent:
        box.press("Enter")

    page.wait_for_timeout(random.randint(1500, 2600))
    try:
        remaining = box.inner_text(timeout=1500).strip()
    except (PWTimeout, PWError):
        remaining = ""
    if remaining and text[:20] in remaining:
        return "failed", "message stayed unsent in compose box"
    return "sent", "dispatched via WhatsApp Web"


# ------------------------------------------------------------------ commands


def cmd_login(args, env: dict[str, str]) -> int:
    print(f"opening WhatsApp Web in persistent profile: {PROFILE_DIR}")
    with wa_browser(env, headless=False) as ctx:
        page = ctx.pages[0]
        if wait_for_wa_ready(page, wait_qr_seconds=args.minutes * 60):
            print("WhatsApp Web session ready and saved.")
            return 0
        print("timed out waiting for QR scan.", file=sys.stderr)
        return 1


def cmd_list(args, env: dict[str, str]) -> int:
    leads = sorted(load_leads(), key=lead_priority)
    state = load_state()
    if not leads:
        print(f"no phone numbers found in {CSV_PATH}")
        return 0
    for lead in leads:
        phones = ", ".join(lead["phones"])
        statuses = [state["leads"].get(p, {}).get("status", "pending") for p in lead["phones"]]
        print(
            f"#{lead['rank']:>2}  {lead['operator_name'][:26]:<26}  "
            f"FB_DM={lead['dm_status'] or '-':<10}  WA={','.join(statuses):<10}  "
            f"{phones}"
        )
    print(f"\n{len(leads)} lead(s) with mobile numbers")
    return 0


def cmd_status(args, env: dict[str, str]) -> int:
    state = load_state()
    counts: dict[str, int] = {}
    for rec in state["leads"].values():
        st = rec.get("status", "unknown")
        counts[st] = counts.get(st, 0) + 1
    sent_today = state["daily_sent"].get(today_key(), 0)
    cap = int(env_get(env, "DUMPTRUCK_DAILY_CAP", "20") or 20)
    print(f"profile: {PROFILE_DIR} ({'exists' if PROFILE_DIR.exists() else 'not created'})")
    print(f"state:   {STATE_PATH}")
    print(f"today:   {sent_today}/{cap if cap > 0 else 'unlimited'} sent")
    print(f"totals:  {counts or '(none yet)'}")
    return 0


def cmd_send(args, env: dict[str, str]) -> int:
    leads = sorted(load_leads(), key=lead_priority)
    state = load_state()
    daily_cap = int(env_get(env, "DUMPTRUCK_DAILY_CAP", "20") or 20)
    run_limit = args.limit
    base_delay = int(env_get(env, "DUMPTRUCK_SEND_DELAY_SEC", "90") or 90)
    today = today_key()
    sent_today = state["daily_sent"].get(today, 0)
    sent_this_run = 0

    queue: list[tuple[dict, str]] = []
    for lead in leads:
        if args.only_failed_fb and lead["dm_status"].lower() not in ("restricted", "failed", "pending", ""):
            continue
        if not args.all_numbers and any(
            state["leads"].get(p, {}).get("status") in ("sent", "replied")
            for p in lead["phones"]
        ):
            continue
        for phone in lead["phones"]:
            if phone in state["leads"]:
                continue
            queue.append((lead, phone))
            if not args.all_numbers:
                break  # Primary phone per operator by default.

    if not queue:
        print("nothing new to message on WhatsApp.")
        return 0

    if not args.ignore_hours:
        hr = datetime.now().hour
        if hr < 8 or hr >= 21:
            print(f"outside Manila outreach hours (8-21, now {hr}:xx). Pass --ignore-hours to run anyway.")
            return 0

    recent_msgs = [r.get("last_message", "") for r in state["leads"].values() if r.get("last_message")]

    if args.dry_run:
        for i, (lead, phone) in enumerate(queue, 1):
            if run_limit is not None and i > run_limit:
                print(f"(stopped at --limit {run_limit})")
                break
            if daily_cap > 0 and sent_today + i - 1 >= daily_cap:
                print(f"(stopped at daily cap {daily_cap})")
                break
            msg, src = generate_initial_message(env, lead, recent_msgs)
            recent_msgs.append(msg)
            print(f"\n[{i}] #{lead['rank']} {lead['operator_name']} ({phone}) [FB={lead['dm_status']}] ({src})")
            print(f"    {msg}")
        return 0

    with wa_browser(env, headless=args.headless) as ctx:
        page = ctx.pages[0]
        if not wait_for_wa_ready(page, wait_qr_seconds=180 if not args.headless else 0):
            print("WhatsApp Web is not signed in. Run `python wa_outreach.py login` first.", file=sys.stderr)
            return 1

        attempted = 0
        for lead, phone in queue:
            if run_limit is not None and sent_this_run >= run_limit:
                print(f"run limit reached ({sent_this_run}/{run_limit}) — stopping.")
                break
            if daily_cap > 0 and sent_today >= daily_cap:
                print(f"daily cap reached ({sent_today}/{daily_cap}) — stopping.")
                break

            msg, src = generate_initial_message(env, lead, recent_msgs)
            recent_msgs.append(msg)
            print(f"\n-> #{lead['rank']} {lead['operator_name']} ({phone}) [{src}]")
            print(f"   {msg}")

            status, detail = send_wa_message(page, phone, msg)
            print(f"   result: {status} ({detail})")
            if status == "logged_out":
                print("session logged out — run `python wa_outreach.py login`.", file=sys.stderr)
                return 1

            now_iso = datetime.now().isoformat(timespec="seconds")
            state["leads"][phone] = {
                "phone": phone,
                "rank": lead["rank"],
                "operator_name": lead["operator_name"],
                "status": status,
                "last_message": msg,
                "source": src,
                "sent_at": now_iso,
                "history": [{"role": "buyer", "text": msg, "at": now_iso}] if status == "sent" else [],
            }
            if status == "sent":
                sent_today += 1
                sent_this_run += 1
                state["daily_sent"][today] = sent_today
            save_state(state)
            attempted += 1

            hit_limit = run_limit is not None and sent_this_run >= run_limit
            hit_cap = daily_cap > 0 and sent_today >= daily_cap
            if attempted < len(queue) and not hit_limit and not hit_cap:
                if status == "sent":
                    wait_s = random.randint(max(20, int(base_delay * 0.7)), max(35, int(base_delay * 1.3)))
                else:
                    wait_s = random.randint(3, 6)
                print(f"   waiting {wait_s}s...")
                time.sleep(wait_s)

    return 0


def _scan_unread_and_reply(page: Page, env: dict[str, str], check_all: bool = False) -> int:
    """Inspect unread (or all visible) #pane-side chats matching tracked leads and reply."""
    state = load_state()
    tracked = {p: rec for p, rec in state["leads"].items() if rec.get("status") in ("sent", "replied")}
    if not tracked:
        return 0

    used_unread_filter = False
    if not check_all:
        try:
            uf = page.locator('#label_item_1, button:has-text("Unread")').first
            if uf.is_visible(timeout=1000):
                uf.click(timeout=2000)
                used_unread_filter = True
                page.wait_for_timeout(1000)
        except (PWTimeout, PWError):
            used_unread_filter = False

    replied_count = 0
    try:
        rows = page.evaluate("""() => {
          const items = document.querySelectorAll('#pane-side [role="listitem"], #pane-side [role="row"]');
          return [...items].map((r, idx) => ({
            idx,
            title: (r.innerText || '').split('\\n')[0].trim(),
            hasUnread: !!r.querySelector('[aria-label*="unread" i]'),
          }));
        }""") or []

        row_loc = page.locator('#pane-side [role="listitem"], #pane-side [role="row"]')
        for item in rows:
            if not check_all and not used_unread_filter and not item.get("hasUnread"):
                continue
            phone = normalize_ph_mobile(str(item.get("title") or ""))
            if not phone or phone not in tracked:
                continue  # Never open or reply to personal / untracked chats.

            rec = tracked[phone]
            try:
                row_loc.nth(int(item["idx"])).click(timeout=3000)
                page.wait_for_timeout(1200)
                incoming = page.evaluate(INCOMING_MSG_JS) or []
                if not incoming:
                    continue
                latest = str(incoming[-1]).strip()
                if not latest or latest == rec.get("last_incoming", ""):
                    continue

                print(f"\n[reply] {rec['operator_name']} ({phone}): {latest}")
                now_iso = datetime.now().isoformat(timespec="seconds")
                rec.setdefault("history", []).append({"role": "operator", "text": latest, "at": now_iso})
                rec["last_incoming"] = latest
                rec["status"] = "replied"

                reply = generate_reply_message(env, rec, latest)
                if reply:
                    compose = _any_visible(page, COMPOSE_SELS, timeout_ms=2000)
                    if compose:
                        box = page.locator(compose).first
                        box.click()
                        box.fill(reply)
                        page.wait_for_timeout(800)
                        box.press("Enter")
                        page.wait_for_timeout(1200)
                        rec["history"].append({"role": "buyer", "text": reply, "at": now_iso})
                        replied_count += 1
                        print(f"  -> replied: {reply}")
                save_state(state)
            except (PWTimeout, PWError):
                continue
    finally:
        if used_unread_filter:
            try:
                af = page.locator('#all-filter, button:has-text("All")').first
                if af.is_visible(timeout=1000):
                    af.click(timeout=2000)
                    page.wait_for_timeout(500)
            except (PWTimeout, PWError):
                pass
    return replied_count


def cmd_watch(args, env: dict[str, str]) -> int:
    """Poll WhatsApp Web unread chats for tracked leads and reply via Qwen."""
    state = load_state()
    tracked = {p: rec for p, rec in state["leads"].items() if rec.get("status") in ("sent", "replied")}
    if not tracked:
        print("no sent WhatsApp leads to watch yet.")
        return 0

    with wa_browser(env, headless=args.headless) as ctx:
        page = ctx.pages[0]
        if not wait_for_wa_ready(page, wait_qr_seconds=180 if not args.headless else 0):
            print("WhatsApp Web is not signed in. Run `python wa_outreach.py login` first.", file=sys.stderr)
            return 1

        print(f"watching {len(tracked)} tracked lead(s) every {args.interval}s (Ctrl+C to stop)...")
        try:
            while True:
                _scan_unread_and_reply(page, env, check_all=args.check_all)
                if args.once:
                    break
                time.sleep(args.interval)
        except KeyboardInterrupt:
            print("\nstopped.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="wa_outreach", description="WhatsApp Web outreach for Dump Truck leads")
    sub = p.add_subparsers(dest="cmd", required=True)

    lo = sub.add_parser("login", help="open WhatsApp Web and scan QR code once")
    lo.add_argument("--minutes", type=int, default=5)
    lo.set_defaults(func=cmd_login)

    li = sub.add_parser("list", help="show shortlist leads with phone numbers & WA status")
    li.set_defaults(func=cmd_list)

    st = sub.add_parser("status", help="show daily count and tracked WhatsApp totals")
    st.set_defaults(func=cmd_status)

    se = sub.add_parser("send", help="message uncontacted leads from dumptruck_shortlist.csv")
    se.add_argument("--limit", type=int, default=None, help="max messages this run")
    se.add_argument("--dry-run", action="store_true", help="preview generated messages without opening browser")
    se.add_argument("--headless", action="store_true", help="run headless after QR login is saved")
    se.add_argument("--only-failed-fb", action="store_true", help="skip leads where FB DM already succeeded")
    se.add_argument("--all-numbers", action="store_true", help="message every number found in a row, not just the primary one")
    se.add_argument("--ignore-hours", action="store_true", help="allow sending outside 8am-9pm")
    se.set_defaults(func=cmd_send)

    wa = sub.add_parser("watch", help="watch tracked leads for WhatsApp replies and reply with Qwen")
    wa.add_argument("--interval", type=int, default=60)
    wa.add_argument("--once", action="store_true")
    wa.add_argument("--check-all", action="store_true", help="also scan visible read chats, not just Unread")
    wa.add_argument("--headless", action="store_true")
    wa.set_defaults(func=cmd_watch)

    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    args = build_parser().parse_args(argv)
    env = load_env()
    return args.func(args, env)


if __name__ == "__main__":
    raise SystemExit(main())
