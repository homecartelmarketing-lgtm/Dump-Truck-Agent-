"""Philippines-only Google Maps dump truck lead finder (scrape only, never posts reviews).

Searches Google Maps (`?hl=en&gl=ph`) across Philippine construction & trucking
queries, enforces strict Philippines geo + dump-truck/hauling relevance filters,
extracts public phone numbers / mobile numbers / websites / Facebook links,
saves everything to `data/google_leads.csv` (read automatically by `wa_outreach.py`),
and optionally imports Facebook-linked businesses into `dumptruck_shortlist.csv`.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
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
DATA_DIR = ROOT / "data"
GOOGLE_LEADS_CSV = DATA_DIR / "google_leads.csv"
SHORTLIST_CSV = ROOT / "dumptruck_shortlist.csv"
PROFILE_DIR = ROOT / "google-profile"
ENV_PATH = ROOT / ".env"

GOOGLE_LEAD_FIELDS = [
    "Rank",
    "Operator_Name",
    "Category",
    "Phone_Number",
    "Mobile_639",
    "Location",
    "Address",
    "Website",
    "Facebook_URL",
    "Maps_URL",
    "Rating",
    "Reviews",
    "Query",
    "Date_Found",
]

SHORTLIST_FIELDS = [
    "Rank",
    "Operator_Name",
    "Group_Name",
    "Group_URL",
    "Post_URL",
    "Author_Profile_URL",
    "Messenger_Thread_ID",
    "Truck_Capacity_CBM",
    "Truck_Type",
    "Unit_Count",
    "Location",
    "Rate_PHP_Per_Month",
    "Rate_PHP_Per_Day",
    "Rate_PHP_Per_Trip",
    "Rate_PHP_Per_CBM",
    "Driver_Included",
    "Fuel_Included",
    "Availability",
    "Phone_Number",
    "Outreach_Status",
    "Comment_Status",
    "DM_Status",
    "Date_Found",
    "Date_Contacted",
    "Post_Snippet",
    "Notes",
]

DEFAULT_PH_QUERIES = [
    "dump truck rental Metro Manila Philippines",
    "dump truck rental Bulacan Philippines",
    "dump truck rental Cavite Philippines",
    "dump truck rental Pampanga Philippines",
    "dump truck rental Laguna Philippines",
    "dump truck rental Batangas Philippines",
    "dump truck rental Rizal Philippines",
    "10 wheeler dump truck hauling Philippines",
    "heavy equipment dump truck rental Cebu Philippines",
    "dump truck rental Davao Philippines",
]

PH_MOBILE_RE = re.compile(r"(?:\+?63|0)?9\d{9}\b")

PH_LOCATION_CUES = (
    "philippines", "metro manila", "ncr", "luzon", "visayas", "mindanao",
    "manila", "quezon city", "makati", "pasig", "taguig", "caloocan",
    "valenzuela", "paranaque", "para\u00f1aque", "las pinas", "las pi\u00f1as",
    "mandaluyong", "marikina", "muntinlupa", "pasay", "malabon", "navotas",
    "san juan", "pateros", "cavite", "bacoor", "imus", "dasmarinas",
    "dasmari\u00f1as", "silang", "general trias", "laguna", "calamba",
    "santa rosa", "binan", "bi\u00f1an", "cabuyao", "san pedro",
    "batangas", "lipa", "tanauan", "nasugbu", "rizal", "antipolo", "cainta",
    "taytay", "bulacan", "malolos", "meycauayan", "marilao", "san jose del monte",
    "santa maria", "pampanga", "angeles", "san fernando", "mabalacat",
    "tarlac", "nueva ecija", "cabanatuan", "pangasinan", "dagupan", "ilocos",
    "la union", "zambales", "subic", "olongapo", "bataan", "quezon", "lucena",
    "bicol", "naga", "legazpi", "cebu", "mandaue", "lapu-lapu", "talisay",
    "davao", "iloilo", "bacolod", "negros", "cagayan de oro", "zamboanga",
    "general santos", "butuan", "palawan", "leyte", "tacloban", "bohol",
    "pangasinan", "barangay", "brgy", "calabarzon", "central luzon",
)

FOREIGN_COUNTRY_CUES = (
    "united states", "usa", "u.s.a", "canada", "australia", "united kingdom",
    "england", "malaysia", "singapore", "indonesia", "thailand", "vietnam",
    "india", "united arab emirates", "dubai", "saudi arabia", "qatar",
    "japan", "south korea", "china", "germany", "france", "nigeria",
    "south africa", "new zealand", "mexico", "brazil",
)

NOISE_BUSINESS_RE = re.compile(
    r"\b(?:car\s+rental|rent\s+a\s+car|van\s+rental|shuttle\s+service|bus\s+rental|"
    r"lipat\s*bahay|movers?|house\s+moving|relocation|furniture\s+delivery|"
    r"wing\s*van|wingvan|closed\s*van|driving\s+school|auto\s+supply|tire\s+supply|"
    r"vulcanizing|car\s+wash|hardware\s+store|motorcycle|gas\s+station|gasoline|"
    r"junk\s*shop|courier|parcel|lalamove|j&t|lbc|grab)\b",
    re.I,
)

TRUCK_INCLUDE_RE = re.compile(
    r"\b(?:dump\s*truck|dumptruck|hauling|trucking|heavy\s+equipment|earthworks|"
    r"excavat|aggregates|panambak|backhoe|quarry|gravel|sand|tipper|10[\-\s]?wheeler|12[\-\s]?wheeler)\b",
    re.I,
)

STEALTH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--disable-infobars",
    "--disable-dev-shm-usage",
    "--no-first-run",
    "--no-default-browser-check",
]

PLACE_DETAIL_JS = """
() => {
  const h1 = document.querySelector('h1');
  const name = h1 ? h1.innerText.trim() : '';
  const catBtn = document.querySelector('button[jsaction*="category"], button.DkEaL');
  const category = catBtn ? catBtn.innerText.trim() : '';

  const textOf = (sel) => {
    const el = document.querySelector(sel);
    if (!el) return '';
    return (el.innerText || el.getAttribute('aria-label') || '').trim();
  };

  let address = textOf('button[data-item-id="address"]');
  if (!address) {
    const a = document.querySelector('[aria-label^="Address:"]');
    if (a) address = (a.getAttribute('aria-label') || '').replace(/^Address:\\s*/i, '').trim();
  }

  let phone = textOf('button[data-item-id^="phone:"]');
  if (!phone) {
    const p = document.querySelector('[aria-label^="Phone:"]');
    if (p) phone = (p.getAttribute('aria-label') || '').replace(/^Phone:\\s*/i, '').trim();
  }

  let website = '';
  const webEl = document.querySelector('a[data-item-id="authority"], button[data-item-id="authority"]');
  if (webEl) {
    website = webEl.getAttribute('href') || webEl.innerText || '';
  }

  const plusCode = textOf('button[data-item-id="oloc"]');
  const ratingEl = document.querySelector('div.F7nice span[aria-hidden="true"]');
  const rating = ratingEl ? ratingEl.innerText.trim() : '';
  const revEl = document.querySelector('div.F7nice span[aria-label*="review" i]');
  const reviews = revEl ? (revEl.getAttribute('aria-label') || '').replace(/[^0-9]/g, '') : '';

  return {
    name, category, address, phone, website: website.trim(), plusCode, rating, reviews,
    url: window.location.href,
  };
}
"""


# ------------------------------------------------------------------ helpers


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


def _clean_maps_text(raw: str) -> str:
    """Strip Material icon glyphs (PUA U+E000..U+F8FF) and collapse whitespace."""
    cleaned = re.sub(r"[\uE000-\uF8FF]+", " ", raw or "")
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_ph_mobile(raw: str) -> str | None:
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 11 and digits.startswith("09"):
        norm = "63" + digits[1:]
    elif len(digits) == 12 and digits.startswith("639"):
        norm = digits
    elif len(digits) == 10 and digits.startswith("9"):
        norm = "63" + digits
    else:
        return None
    # Reject placeholder/dummy numbers like 0999-999-9999 or 0900-000-0000.
    if len(set(norm[3:])) <= 2:
        return None
    return norm


def extract_ph_mobiles(text: str) -> list[str]:
    compact = re.sub(r"(?<=\d)[\s\-().]+(?=\d)", "", text or "")
    found: list[str] = []
    seen: set[str] = set()
    for m in PH_MOBILE_RE.findall(compact):
        norm = normalize_ph_mobile(m)
        if norm and norm not in seen:
            seen.add(norm)
            found.append(norm)
    return found


def is_philippines_lead(address: str, plus_code: str, phone: str) -> bool:
    """Strict Philippines-only filter. Rejects foreign addresses and non-+63 codes."""
    blob = f"{address} {plus_code}".lower()
    for foreign in FOREIGN_COUNTRY_CUES:
        if re.search(rf"\b{re.escape(foreign)}\b", blob):
            return False

    p_clean = re.sub(r"[\s\-()]", "", phone or "")
    if p_clean.startswith("+") and not p_clean.startswith("+63"):
        return False

    if any(cue in blob for cue in PH_LOCATION_CUES):
        return True
    if p_clean.startswith("+63") or normalize_ph_mobile(phone):
        return True
    return False


def is_relevant_trucking_lead(name: str, category: str) -> bool:
    """Keep dump truck, hauling, aggregates, earthworks, or heavy equipment operators."""
    blob = f"{name} {category}".strip()
    if not blob:
        return False
    if NOISE_BUSINESS_RE.search(blob) and not re.search(r"\b(?:dump\s*truck|dumptruck|hauling|earthworks)\b", blob, re.I):
        return False
    return bool(TRUCK_INCLUDE_RE.search(blob))


def extract_location_short(address: str, query: str) -> str:
    if address:
        parts = [p.strip() for p in address.split(",") if p.strip()]
        if len(parts) >= 2:
            return ", ".join(parts[-3:-1]) if parts[-1].lower() == "philippines" and len(parts) >= 3 else ", ".join(parts[-2:])
        return address[:80]
    return query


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


def _scan_website_for_contacts(website: str) -> tuple[list[str], str]:
    """Best-effort fetch of business website for PH mobile numbers and Facebook Page links."""
    if not website or not website.startswith(("http://", "https://")):
        return [], ""
    if "facebook.com" in website.lower():
        return [], website
    try:
        req = urllib.request.Request(
            website,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text" not in ctype and "html" not in ctype:
                return [], ""
            html = resp.read(250_000).decode("utf-8", errors="ignore")
    except (OSError, urllib.error.URLError, TimeoutError, ValueError):
        return [], ""

    mobiles = extract_ph_mobiles(html)
    fb_match = re.search(r"https?://(?:www\.|m\.)?facebook\.com/[A-Za-z0-9._/?=&%-]+", html, re.I)
    fb_url = ""
    if fb_match:
        cand = fb_match.group(0).rstrip(".,;\"'")
        if "/sharer" not in cand.lower() and "/plugins" not in cand.lower():
            fb_url = cand
    return mobiles, fb_url


@contextmanager
def maps_browser(env: dict[str, str], headless: bool = True) -> Iterator[BrowserContext]:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    proxy = _parse_proxy(os.environ.get("DUMPTRUCK_PROXY_URL") or env.get("DUMPTRUCK_PROXY_URL", ""))
    with sync_playwright() as p:
        kwargs: dict = {
            "user_data_dir": str(PROFILE_DIR),
            "headless": headless,
            "channel": "chrome",
            "locale": "en-US",
            "timezone_id": "Asia/Manila",
            "args": STEALTH_ARGS,
            "ignore_default_args": ["--enable-automation", "--no-sandbox"],
        }
        if proxy:
            kwargs["proxy"] = proxy
        try:
            ctx = p.chromium.launch_persistent_context(**kwargs)
        except PWError:
            kwargs.pop("channel", None)
            ctx = p.chromium.launch_persistent_context(**kwargs)
        try:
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


# ------------------------------------------------------------------ scraping


def scrape_query(page: Page, query: str, scrolls: int = 3,
                 max_places: int = 15, scan_websites: bool = True) -> list[dict]:
    search_url = f"https://www.google.com/maps/search/{urllib.parse.quote_plus(query)}?hl=en&gl=ph"
    page.goto(search_url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(3000)

    for sel in ('button:has-text("Accept all")', 'button:has-text("I agree")'):
        try:
            if page.locator(sel).first.is_visible(timeout=900):
                page.locator(sel).first.click(timeout=2000)
                page.wait_for_timeout(1500)
                break
        except (PWTimeout, PWError):
            pass

    try:
        page.wait_for_selector('a[href*="/maps/place/"]', timeout=15000)
    except (PWTimeout, PWError):
        pass

    for _ in range(max(0, scrolls)):
        try:
            page.locator('div[role="feed"]').first.evaluate("el => el.scrollBy(0, 2400)")
        except PWError:
            break
        page.wait_for_timeout(1200)

    hrefs = page.evaluate("""() => {
      const out = [], seen = new Set();
      for (const a of document.querySelectorAll('a[href*="/maps/place/"]')) {
        const href = (a.href || '').split('?')[0];
        if (href && !seen.has(href)) {
          seen.add(href);
          out.push(href);
        }
      }
      return out;
    }""") or []

    # Single-result redirect landed straight on a place page.
    if not hrefs and "/maps/place/" in (page.url or ""):
        hrefs = [page.url.split("?")[0]]

    results: list[dict] = []
    today = datetime.now().strftime("%Y-%m-%d")

    for href in hrefs[:max_places]:
        try:
            place_url = f"{href}?hl=en&gl=ph"
            if (page.url or "").split("?")[0] != href:
                page.goto(place_url, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(1800)
            detail = page.evaluate(PLACE_DETAIL_JS) or {}
        except (PWTimeout, PWError):
            continue

        name = _clean_maps_text(detail.get("name") or "")
        category = _clean_maps_text(detail.get("category") or "")
        address = _clean_maps_text(detail.get("address") or "")
        phone = _clean_maps_text(detail.get("phone") or "")
        website = _clean_maps_text(detail.get("website") or "")
        plus_code = _clean_maps_text(detail.get("plusCode") or "")

        if not name:
            continue
        if not is_philippines_lead(address, plus_code, phone):
            continue
        if not is_relevant_trucking_lead(name, category):
            continue

        mobiles = extract_ph_mobiles(phone)
        fb_url = website if "facebook.com" in website.lower() else ""
        if scan_websites and website and (not mobiles or not fb_url):
            web_mobiles, web_fb = _scan_website_for_contacts(website)
            for m in web_mobiles:
                if m not in mobiles:
                    mobiles.append(m)
            if not fb_url and web_fb:
                fb_url = web_fb

        mobile_str = ";".join(mobiles)
        display_phone = phone or (f"0{mobiles[0][2:]}" if mobiles else "")
        results.append({
            "Operator_Name": name,
            "Category": category,
            "Phone_Number": display_phone,
            "Mobile_639": mobile_str,
            "Location": extract_location_short(address, query),
            "Address": address,
            "Website": "" if "facebook.com" in website.lower() else website,
            "Facebook_URL": fb_url,
            "Maps_URL": href,
            "Rating": detail.get("rating") or "",
            "Reviews": detail.get("reviews") or "",
            "Query": query,
            "Date_Found": today,
        })

    return results


# ------------------------------------------------------------------ storage


def _load_csv(path: Path, fields: list[str]) -> list[dict[str, str]]:
    if not path.exists():
        return []
    rows: list[dict[str, str]] = []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        for raw in csv.DictReader(fh):
            rows.append({k: str(raw.get(k) or "").strip() for k in fields})
    return rows


def _write_csv_atomic(path: Path, fields: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    for idx, r in enumerate(rows, 1):
        r["Rank"] = str(idx)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})
    tmp.replace(path)


def merge_google_leads(new_rows: list[dict[str, str]], path: Path = GOOGLE_LEADS_CSV) -> tuple[int, int]:
    existing = _load_csv(path, GOOGLE_LEAD_FIELDS)
    seen_urls = {r["Maps_URL"] for r in existing if r.get("Maps_URL")}
    seen_names = {r["Operator_Name"].lower() for r in existing if r.get("Operator_Name")}
    seen_phones = set()
    for r in existing:
        for p in (r.get("Mobile_639") or "").split(";"):
            if p.strip():
                seen_phones.add(p.strip())

    added = 0
    for row in new_rows:
        url = row.get("Maps_URL", "")
        name_k = row.get("Operator_Name", "").lower()
        phones = {p for p in (row.get("Mobile_639") or "").split(";") if p}
        if (url and url in seen_urls) or (name_k and name_k in seen_names) or (phones and phones & seen_phones):
            continue
        existing.append({k: str(row.get(k, "")) for k in GOOGLE_LEAD_FIELDS})
        if url:
            seen_urls.add(url)
        if name_k:
            seen_names.add(name_k)
        seen_phones.update(phones)
        added += 1

    _write_csv_atomic(path, GOOGLE_LEAD_FIELDS, existing)
    return added, len(existing)


def import_fb_leads_to_shortlist(google_rows: list[dict[str, str]],
                                 shortlist_path: Path = SHORTLIST_CSV) -> int:
    """Import Google-discovered businesses that carry a facebook.com Page URL."""
    if not shortlist_path.exists():
        return 0
    existing = _load_csv(shortlist_path, SHORTLIST_FIELDS)
    seen_names = {r["Operator_Name"].lower() for r in existing if r.get("Operator_Name")}
    seen_fb = {r["Author_Profile_URL"].rstrip("/").lower() for r in existing if r.get("Author_Profile_URL")}

    added = 0
    for row in google_rows:
        fb = (row.get("Facebook_URL") or "").strip()
        name = (row.get("Operator_Name") or "").strip()
        if not fb or not name:
            continue
        if name.lower() in seen_names or fb.rstrip("/").lower() in seen_fb:
            continue
        existing.append({
            "Rank": "",
            "Operator_Name": name,
            "Group_Name": "Google Maps PH",
            "Group_URL": "",
            "Post_URL": "",
            "Author_Profile_URL": fb,
            "Messenger_Thread_ID": "",
            "Truck_Capacity_CBM": "",
            "Truck_Type": "Dump Truck Rental",
            "Unit_Count": "",
            "Location": row.get("Location", "Philippines"),
            "Rate_PHP_Per_Month": "",
            "Rate_PHP_Per_Day": "",
            "Rate_PHP_Per_Trip": "",
            "Rate_PHP_Per_CBM": "",
            "Driver_Included": "",
            "Fuel_Included": "",
            "Availability": "",
            "Phone_Number": row.get("Phone_Number", ""),
            "Outreach_Status": "Pending",
            "Comment_Status": "N/A",
            "DM_Status": "Pending",
            "Date_Found": row.get("Date_Found", ""),
            "Date_Contacted": "",
            "Post_Snippet": f"Google Maps PH ({row.get('Category', '')}) - {row.get('Address', '')}",
            "Notes": f"Maps: {row.get('Maps_URL', '')}",
        })
        seen_names.add(name.lower())
        seen_fb.add(fb.rstrip("/").lower())
        added += 1

    if added:
        _write_csv_atomic(shortlist_path, SHORTLIST_FIELDS, existing)
    return added


# ------------------------------------------------------------------ CLI


def cmd_scrape(args, env: dict[str, str]) -> int:
    queries = list(args.query) if args.query else list(DEFAULT_PH_QUERIES[:args.max_queries])
    all_rows: list[dict[str, str]] = []

    with maps_browser(env, headless=not args.headed) as ctx:
        page = ctx.pages[0]
        for i, q in enumerate(queries, 1):
            print(f"[{i}/{len(queries)}] searching PH Google Maps: {q}", flush=True)
            rows = scrape_query(
                page,
                q,
                scrolls=args.scrolls,
                max_places=args.per_query,
                scan_websites=not args.no_website_scan,
            )
            print(f"   kept {len(rows)} PH trucking lead(s) ({sum(1 for r in rows if r['Mobile_639'])} mobile)", flush=True)
            for r in rows:
                print(f"   - {r['Operator_Name']} | {r['Phone_Number'] or '-'} | {r['Location']}")
            all_rows.extend(rows)
            if i < len(queries):
                time.sleep(1.5)

    added, total = merge_google_leads(all_rows)
    print(f"\nsaved -> {GOOGLE_LEADS_CSV} (+{added} new, {total} total)")
    if args.import_fb_shortlist:
        fb_added = import_fb_leads_to_shortlist(all_rows)
        print(f"imported {fb_added} Facebook-linked lead(s) into {SHORTLIST_CSV}")
    return 0


def cmd_list(args, env: dict[str, str]) -> int:
    rows = _load_csv(GOOGLE_LEADS_CSV, GOOGLE_LEAD_FIELDS)
    if not rows:
        print(f"no rows yet in {GOOGLE_LEADS_CSV} — run `python google_leads.py scrape`")
        return 0
    for r in rows:
        mob = r["Mobile_639"] or "-"
        print(f"#{r['Rank']:>2}  {r['Operator_Name'][:28]:<28}  mob={mob:<14}  {r['Location'][:26]:<26}  {r['Phone_Number']}")
    with_mob = sum(1 for r in rows if r["Mobile_639"])
    print(f"\n{len(rows)} PH Google lead(s) ({with_mob} with mobile numbers for WhatsApp/Viber)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="google_leads", description="Philippines-only Google Maps dump truck lead scraper")
    sub = p.add_subparsers(dest="cmd", required=True)

    sc = sub.add_parser("scrape", help="scrape PH dump truck operators from Google Maps")
    sc.add_argument("--query", action="append", help="custom search query (repeatable)")
    sc.add_argument("--max-queries", type=int, default=4, help="how many default PH regional queries to run")
    sc.add_argument("--per-query", type=int, default=12, help="max places to inspect per query")
    sc.add_argument("--scrolls", type=int, default=2, help="feed scrolls per query")
    sc.add_argument("--headed", action="store_true", help="show Chrome window")
    sc.add_argument("--no-website-scan", action="store_true", help="skip fetching websites for extra mobiles/FB URLs")
    sc.add_argument("--import-fb-shortlist", action="store_true", help="also add FB-Page-linked leads into dumptruck_shortlist.csv")
    sc.set_defaults(func=cmd_scrape)

    li = sub.add_parser("list", help="list scraped PH leads from data/google_leads.csv")
    li.set_defaults(func=cmd_list)

    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    args = build_parser().parse_args(argv)
    env = load_env()
    return args.func(args, env)


if __name__ == "__main__":
    raise SystemExit(main())
