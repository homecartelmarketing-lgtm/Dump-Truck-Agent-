#!/usr/bin/env python3
"""
Facebook Groups & Messenger 18 CBM Dump Truck Rental Sourcing Agent
Drives a dedicated logged-in Chrome instance via Chrome DevTools Protocol (CDP :9227).

Commands:
  launch          - Open dedicated Chrome profile on port 9227 for Facebook login
  status          - Check CDP connection and summarize facebook_groups.csv + dumptruck_shortlist.csv
  check-login     - Verify Facebook login & checkpoint status in Chrome :9227
  discover-groups - Discover PH dump truck Facebook Groups (Search + Joined + groups.txt)
  search          - Search ALL discovered FB Groups + global posts for 18 CBM dump trucks for rent
  engage          - Dry-run (default) or live (--send --yes) Comment + Messenger DM outreach
  inbox           - Watch Facebook Messenger + Message Requests, extract PHP rates, draft/send replies
  reply           - Send one validated manual Messenger follow-up to an operator
  auto            - One-step: discover groups (if empty) + search 18 CBM posts + engage
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import csv
import datetime
import hashlib
import io
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import dumptruck_hub_client
import dumptruck_llm
import dumptruck_lock
import dumptruck_paths
import dumptruck_proxy
import dumptruck_safety
import dumptruck_state

try:
    import websockets
except ImportError:
    print("ERROR: Missing `websockets` package. Run via run_agent.bat or `pip install websockets`.", file=sys.stderr)
    sys.exit(1)

BASE_DIR = dumptruck_paths.get_app_dir()
DEFAULT_GROUPS_TXT = BASE_DIR / "groups.txt"
DEFAULT_GROUPS_CSV = BASE_DIR / "facebook_groups.csv"
DEFAULT_LEADS_CSV = BASE_DIR / "dumptruck_shortlist.csv"
DEFAULT_PROFILE_DIR = (
    Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    / "hermes"
    / "cache"
    / "chrome-dumptruck-fb-profile"
)
DEFAULT_PORT = 9227
FACEBOOK_HOME_URL = "https://www.facebook.com/"
FACEBOOK_MESSAGES_URL = "https://www.facebook.com/messages/t/"
FACEBOOK_REQUESTS_URL = "https://www.facebook.com/messages/requests/"
FACEBOOK_JOINS_URL = "https://www.facebook.com/groups/joins/"

GROUP_FIELDS = [
    "Group_ID",
    "Group_Name",
    "Group_URL",
    "Source",
    "Member_Count",
    "Privacy",
    "Status",
    "Last_Scanned",
    "Matching_Posts_Found",
    "Notes",
]

LEAD_FIELDS = [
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

TARGET_PRICE_PHP = 15000
MIN_CAPACITY_CBM = 18
DEFAULT_DAILY_CAP = 20
DEFAULT_SEND_DELAY_SEC = 115.0  # ~95–150s with 0.85–1.3x jitter

DEFAULT_SEARCH_QUERIES = [
    "dump truck for rent",
    "10 wheeler dump truck for rent",
    "20 cbm dump truck for rent",
    "18cbm dump truck for rent",
    "dumptruck for rent",
    "10w dump truck for rent",
    "pa rent dump truck",
    "pa arkila dump truck",
    "available 10 wheeler dump truck",
    "howo dump truck for rent",
    "shacman dump truck for rent",
    "sinotruk dump truck for rent",
    "faw dump truck for rent",
    "isuzu giga dump truck for rent",
    "hino 10 wheeler dump truck for rent",
    "22cbm dump truck for rent",
    "18 cubic dump truck",
    "12 wheeler dump truck for rent",
    "dump truck for rent bulacan",
    "dump truck for rent pampanga",
    "dump truck for rent cavite",
    "dump truck for rent laguna",
    "dump truck for rent batangas",
    "dump truck for rent rizal",
    "dump truck for rent tarlac",
    "dump truck for rent nueva ecija",
    "dump truck for rent metro manila",
    "dump truck hauling services philippines",
]

IN_GROUP_SEARCH_TERMS = [
    "for rent",
    "available",
    "10 wheeler",
    "howo",
    "20cbm",
    "arkila",
]

PAGE_SEARCH_QUERIES = [
    "dump truck rental philippines",
    "10 wheeler dump truck for rent",
    "heavy equipment dump truck rental",
    "hauling dump truck services philippines",
]

MARKETPLACE_SEARCH_QUERIES = [
    "dump truck for rent",
    "10 wheeler dump truck for rent",
    "howo dump truck for rent",
]


def _read_env_setting(key: str, default: str = "", base_dir: Path | None = None) -> str:
    val = (os.environ.get(key) or "").strip()
    if val:
        return val
    env_file = (Path(base_dir) if base_dir else BASE_DIR) / ".env"
    if env_file.exists():
        val = (dumptruck_llm._parse_dotenv(env_file).get(key) or "").strip()
        if val:
            return val
    return default


def resolve_daily_cap(explicit: int | None = None, base_dir: Path | None = None) -> int:
    """Return configured daily cold-DM cap (`0` = unlimited, default `20` Safe High-Volume)."""
    if explicit is not None:
        return max(0, int(explicit))
    raw = _read_env_setting("DUMPTRUCK_DAILY_CAP", str(DEFAULT_DAILY_CAP), base_dir=base_dir)
    try:
        return max(0, int(raw))
    except ValueError:
        return DEFAULT_DAILY_CAP


def resolve_send_delay(explicit: float | None = None, base_dir: Path | None = None) -> float:
    if explicit is not None:
        return max(0.0, float(explicit))
    raw = _read_env_setting("DUMPTRUCK_SEND_DELAY_SEC", str(DEFAULT_SEND_DELAY_SEC), base_dir=base_dir)
    try:
        return max(10.0, float(raw))
    except ValueError:
        return DEFAULT_SEND_DELAY_SEC


def resolve_active_hours(base_dir: Path | None = None) -> tuple[int, int]:
    """Return `(start_hour, end_hour)` Manila active window; `0-24` means 24/7."""
    raw = _read_env_setting("DUMPTRUCK_ACTIVE_HOURS", "8-21", base_dir=base_dir)
    m = re.match(r"^\s*(\d{1,2})\s*[-:]\s*(\d{1,2})\s*$", raw)
    if m:
        s_h, e_h = int(m.group(1)), int(m.group(2))
        if 0 <= s_h < e_h <= 24:
            return s_h, e_h
    return 8, 21


def resolve_profile_dir(explicit: str | Path | None = None) -> Path:
    raw = str(explicit or "").strip()
    if raw:
        return Path(raw).expanduser()
    env_dir = (os.environ.get("DUMPTRUCK_CHROME_PROFILE") or "").strip()
    if not env_dir:
        env_file = BASE_DIR / ".env"
        if env_file.exists():
            env_dir = (dumptruck_llm._parse_dotenv(env_file).get("DUMPTRUCK_CHROME_PROFILE") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return DEFAULT_PROFILE_DIR


def find_chrome_exe() -> str:
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Google\Chrome\Application\chrome.exe"),
    ]
    for p in candidates:
        if p and os.path.exists(p):
            return p
    return "chrome"


def _spawn_detached_chrome(cmd: list[str]) -> None:
    kwargs: dict[str, Any] = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        kwargs["close_fds"] = True
    subprocess.Popen(cmd, **kwargs)


def _build_chrome_launch_cmd(
    chrome: str,
    profile_dir: Path,
    port: int,
    start_url: str,
    proxy_bridge_url: str | None = None,
) -> list[str]:
    cmd = [
        chrome,
        f"--user-data-dir={profile_dir}",
        f"--remote-debugging-port={port}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    cmd.extend(dumptruck_proxy.build_chrome_proxy_flags(proxy_bridge_url))
    cmd.append(start_url)
    return cmd


def cdp_get_json(port: int, path: str, timeout: float = 3.0) -> Any:
    url = f"http://127.0.0.1:{port}{path}"
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_active_tab(port: int) -> dict[str, Any]:
    tabs = cdp_get_json(port, "/json/list")
    pages = [t for t in tabs if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
    if not pages:
        raise RuntimeError(f"No Chrome page tab found on port {port}. Run `launch` first.")
    for t in pages:
        if "facebook.com" in (t.get("url") or "").lower():
            return t
    return pages[0]


def ensure_chrome_online(port: int, profile_dir: Path | None = None, wait_s: float = 6.0) -> dict[str, Any]:
    bridge_url, masked_upstream = dumptruck_proxy.ensure_proxy_bridge_running(base_dir=BASE_DIR)
    try:
        return get_active_tab(port)
    except Exception:
        pass
    pdir = Path(profile_dir) if profile_dir else resolve_profile_dir()
    pdir.mkdir(parents=True, exist_ok=True)
    chrome = find_chrome_exe()
    cmd = _build_chrome_launch_cmd(chrome, pdir, port, FACEBOOK_HOME_URL, proxy_bridge_url=bridge_url)
    _spawn_detached_chrome(cmd)
    if bridge_url:
        print(f"[Auto-Launch] Proxy bridge active: {bridge_url} -> {masked_upstream}")
    print(f"[Auto-Launch] Chrome was offline; launched dedicated Facebook Chrome on port {port}...")
    deadline = time.time() + wait_s
    while time.time() < deadline:
        try:
            return get_active_tab(port)
        except Exception:
            time.sleep(0.5)
    raise RuntimeError(f"Chrome CDP still offline on port {port} after auto-launch.")


class CDPSession:
    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.ws = None
        self._mid = 0

    async def __aenter__(self):
        self.ws = await websockets.connect(self.ws_url, max_size=50 * 1024 * 1024)
        await self.send("Page.enable")
        await self.send("DOM.enable")
        # Prevent Facebook's beforeunload ("Leave site? Changes you made may not be saved.") from freezing navigation
        try:
            await self.send(
                "Page.addScriptToEvaluateOnNewDocument",
                {
                    "source": (
                        "(function(){"
                        "var orig = window.addEventListener;"
                        "window.addEventListener = function(t, l, o){ if (t === 'beforeunload') return; return orig.call(this, t, l, o); };"
                        "Object.defineProperty(window, 'onbeforeunload', { get: function(){ return null; }, set: function(){}, configurable: true });"
                        "})();"
                    )
                },
            )
        except Exception:
            pass
        # Dismiss any stale Leave-site dialog already blocking the tab
        try:
            await self.send("Page.handleJavaScriptDialog", {"accept": True})
        except Exception:
            pass
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self.ws:
            await self.ws.close()

    async def send(self, method: str, params: dict | None = None) -> dict[str, Any]:
        assert self.ws is not None, "CDPSession not connected"
        self._mid += 1
        cid = self._mid
        await self.ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            raw = await asyncio.wait_for(self.ws.recv(), timeout=30.0)
            data = json.loads(raw)
            if data.get("method") == "Page.javascriptDialogOpening":
                # Auto-accept Chrome's native "Leave site?" / beforeunload dialog so automation never hangs
                self._mid += 1
                await self.ws.send(
                    json.dumps(
                        {
                            "id": self._mid,
                            "method": "Page.handleJavaScriptDialog",
                            "params": {"accept": True},
                        }
                    )
                )
                continue
            if data.get("id") == cid:
                if "error" in data:
                    raise RuntimeError(f"CDP error {method}: {data['error']}")
                return data.get("result") or {}

    async def eval(self, expression: str) -> Any:
        res = await self.send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        if res.get("exceptionDetails"):
            raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
        return (res.get("result") or {}).get("value")

    async def navigate(self, url: str, wait_s: float = 3.5) -> str:
        if not dumptruck_safety.is_allowed_facebook_url(url):
            raise ValueError(f"Blocked non-Facebook URL navigation: {url}")
        try:
            await self.send("Runtime.evaluate", {"expression": "window.onbeforeunload = null; true;"})
        except Exception:
            pass
        await self.send("Page.navigate", {"url": url})
        # Wait briefly and accept any late beforeunload prompt if Chrome still popped one
        await asyncio.sleep(0.4)
        try:
            await self.send("Page.handleJavaScriptDialog", {"accept": True})
        except Exception:
            pass
        await asyncio.sleep(max(0.1, wait_s - 0.4))
        return str(await self.eval("window.location.href") or "")

    async def page_url_and_text(self) -> tuple[str, str]:
        data = await self.eval(
            "(function(){ return { url: window.location.href || '', text: (document.body && document.body.innerText ? document.body.innerText.slice(0, 6000) : '') }; })()"
        )
        if not isinstance(data, dict):
            return "", ""
        return str(data.get("url") or ""), str(data.get("text") or "")

    async def scroll_feed(self, steps: int = 3, pause_s: float = 2.0) -> None:
        for _ in range(max(1, steps)):
            await self.eval("window.scrollBy(0, Math.floor(window.innerHeight * 1.45)); true;")
            await asyncio.sleep(pause_s + random.uniform(0.3, 1.1))

    async def click_point(self, x: float, y: float) -> None:
        for evt in ("mouseMoved", "mousePressed", "mouseReleased"):
            params: dict[str, Any] = {"type": evt, "x": float(x), "y": float(y)}
            if evt != "mouseMoved":
                params["button"] = "left"
                params["clickCount"] = 1
            await self.send("Input.dispatchMouseEvent", params)
            await asyncio.sleep(0.08)

    async def clear_focused_input(self) -> None:
        # Select all + Backspace so leftover Facebook/Messenger drafts never glue onto new messages
        await self.send(
            "Input.dispatchKeyEvent",
            {"type": "rawKeyDown", "modifiers": 2, "windowsVirtualKeyCode": 65, "key": "a", "code": "KeyA"},
        )
        await self.send(
            "Input.dispatchKeyEvent",
            {"type": "keyUp", "modifiers": 2, "windowsVirtualKeyCode": 65, "key": "a", "code": "KeyA"},
        )
        await asyncio.sleep(0.05)
        await self.send(
            "Input.dispatchKeyEvent",
            {"type": "rawKeyDown", "windowsVirtualKeyCode": 8, "key": "Backspace", "code": "Backspace"},
        )
        await self.send(
            "Input.dispatchKeyEvent",
            {"type": "keyUp", "windowsVirtualKeyCode": 8, "key": "Backspace", "code": "Backspace"},
        )
        await asyncio.sleep(0.1)

    async def insert_text_and_enter(self, text: str, *, submit: bool = True) -> None:
        # Replace hard newlines with spaces for single-bubble Messenger/comment dispatch
        clean = " ".join(line.strip() for line in (text or "").splitlines() if line.strip())
        await self.send("Input.insertText", {"text": clean})
        await asyncio.sleep(0.35)
        if submit:
            # Proven Facebook rule: rawKeyDown with "\r" and keyUp without text avoids newline artifacts
            await self.send(
                "Input.dispatchKeyEvent",
                {
                    "type": "rawKeyDown",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                    "key": "Enter",
                    "code": "Enter",
                    "text": "\r",
                    "unmodifiedText": "\r",
                },
            )
            await self.send(
                "Input.dispatchKeyEvent",
                {
                    "type": "keyUp",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                    "key": "Enter",
                    "code": "Enter",
                },
            )

    async def capture_screenshot(self, out_path: Path) -> bool:
        """Capture a PNG screenshot of the live Chrome :9227 viewport via CDP Page.captureScreenshot."""
        try:
            res = await self.send("Page.captureScreenshot", {"format": "png", "fromSurface": True}, timeout=10.0)
            b64 = str((res or {}).get("data") or "")
            if not b64:
                return False
            raw = base64.b64decode(b64)
            out_path = Path(out_path)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(raw)
            return True
        except Exception:
            return False


async def record_debug_snapshot(
    cdp: CDPSession | None,
    *,
    base_dir: Path = BASE_DIR,
    tag: str = "error",
    operator: str = "",
    reason: str = "",
    extra: dict[str, Any] | None = None,
    max_shots: int = 40,
) -> dict[str, Any]:
    """Flight recorder: auto-capture a PNG screenshot + structured JSONL trace whenever outreach fails or hits a safety block."""
    shots_dir = Path(base_dir) / "data" / "debug_shots"
    shots_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_tag = re.sub(r"[^a-z0-9_-]+", "_", (tag or "err").lower()).strip("_")[:28] or "err"
    safe_op = re.sub(r"[^a-z0-9_-]+", "_", (operator or "page").lower()).strip("_")[:28] or "page"
    filename = f"{stamp}_{safe_tag}_{safe_op}.png"
    out_png = shots_dir / filename

    cur_url = ""
    shot_ok = False
    if cdp is not None:
        try:
            cur_url = str(await cdp.eval("window.location.href") or "")
        except Exception:
            cur_url = ""
        shot_ok = await cdp.capture_screenshot(out_png)

    entry: dict[str, Any] = {
        "at": datetime.datetime.now().isoformat(timespec="seconds"),
        "tag": safe_tag,
        "operator": operator,
        "reason": reason,
        "url": cur_url[:300],
        "screenshot": filename if shot_ok else "",
        "extra": extra or {},
    }
    try:
        log_jsonl = shots_dir / "flight_recorder.jsonl"
        with log_jsonl.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass

    # Auto-prune oldest PNGs beyond max_shots so disk usage stays tiny
    try:
        pngs = sorted(shots_dir.glob("*.png"), key=lambda p: p.stat().st_mtime)
        if len(pngs) > max_shots:
            for old in pngs[:-max_shots]:
                old.unlink(missing_ok=True)
    except OSError:
        pass

    if shot_ok:
        print(f"  [Flight Recorder] Captured screenshot -> data/debug_shots/{filename} ({reason or safe_tag})", flush=True)
    return entry


def _handle_fb_gate(
    state: dict[str, Any],
    url: str,
    *,
    page_text: str = "",
    context: str = "",
    state_path: Path = dumptruck_state.DEFAULT_STATE_FILE,
) -> str:
    sp = Path(state_path)
    base_dir = sp.parent.parent if sp.parent.name.lower() == "data" else sp.parent
    if dumptruck_safety.is_facebook_checkpoint_url(url, page_text=page_text):
        dumptruck_state.set_cooldown(state, minutes=1440, reason="facebook_checkpoint")
        dumptruck_state.save_state(state, state_path)
        dumptruck_hub_client.report_event(
            level="critical",
            step="facebook_gate",
            error_code="facebook_checkpoint",
            message=f"Facebook checkpoint/restriction on {context}. Paused 24h — resolve in Chrome :9227.",
            detail=url,
            base_dir=base_dir,
        )
        print(f"  ! STOP: Facebook checkpoint/restriction detected on {context} ({url}).")
        print("    Paused automation for 24h. Resolve manually in Chrome :9227 before resuming (--force).")
        return "checkpoint"
    if dumptruck_safety.is_facebook_login_url(url, page_text=page_text):
        dumptruck_state.set_cooldown(state, minutes=60, reason="facebook_login_required")
        dumptruck_state.save_state(state, state_path)
        dumptruck_hub_client.report_event(
            level="critical",
            step="facebook_gate",
            error_code="facebook_login_required",
            message=f"Facebook login required on {context}. Sign in on Chrome :9227.",
            detail=url,
            base_dir=base_dir,
        )
        print(f"  ! STOP: Facebook login required on {context}. Sign in on Chrome :9227 and re-run.")
        return "login_required"
    return ""


# ---------- CSV & Seed Helpers ----------


def load_seed_groups_and_queries(groups_txt: Path = DEFAULT_GROUPS_TXT) -> tuple[list[str], list[str]]:
    urls: list[str] = []
    queries: list[str] = []
    p = Path(groups_txt)
    if not p.exists():
        return urls, list(DEFAULT_SEARCH_QUERIES)
    for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.upper().startswith("QUERY:"):
            q = line.split(":", 1)[1].strip()
            if q and q not in queries:
                queries.append(q)
            continue
        gid, canon = dumptruck_safety.normalize_fb_group_url(line)
        if gid and canon not in urls:
            urls.append(canon)
    return urls, queries or list(DEFAULT_SEARCH_QUERIES)


def _resolve_base_dir(args: argparse.Namespace) -> Path:
    explicit = getattr(args, "base_dir", "")
    if explicit:
        return Path(explicit)
    st = getattr(args, "state_path", "")
    if st:
        p = Path(st)
        return p.parent.parent if p.parent.name.lower() == "data" else p.parent
    return BASE_DIR


def _make_post_key(row: dict[str, Any]) -> str:
    post_url = dumptruck_safety.normalize_fb_post_url(str(row.get("Post_URL") or ""))
    if post_url:
        return post_url
    raw = "|".join(
        [
            str(row.get("Operator_Name") or "").strip().lower(),
            str(row.get("Group_URL") or "").strip().lower(),
            str(row.get("Author_Profile_URL") or "").strip().lower(),
            str(row.get("Post_Snippet") or "").strip()[:160].lower(),
        ]
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"hash:{digest}"


def _read_csv_sanitized(path: Path) -> str:
    raw_bytes = path.read_bytes()
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    return text.replace("\x00", "")


def _write_csv_atomic(path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=p.stem + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for r in rows:
                writer.writerow({k: str(r.get(k) or "").strip() for k in fieldnames})
        # Windows transient PermissionError when dashboard/watchdog reads the CSV at the same instant
        last_err: OSError | None = None
        for attempt in range(8):
            try:
                os.replace(tmp_name, p)
                last_err = None
                break
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.08 * (attempt + 1))
        if last_err is not None:
            # Fallback direct overwrite (handles Windows Defender locks on fresh .tmp files)
            try:
                with open(p, "w", encoding="utf-8", newline="") as fh:
                    writer = csv.DictWriter(fh, fieldnames=fieldnames)
                    writer.writeheader()
                    for r in rows:
                        writer.writerow({k: str(r.get(k) or "").strip() for k in fieldnames})
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                return
            except PermissionError:
                raise last_err
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_groups_csv(path: Path = DEFAULT_GROUPS_CSV) -> list[dict[str, str]]:
    p = Path(path)
    if not p.exists():
        return []
    rows: list[dict[str, str]] = []
    try:
        reader = csv.DictReader(io.StringIO(_read_csv_sanitized(p)))
        for row in reader:
            clean = {k: str(row.get(k) or "").strip() for k in GROUP_FIELDS}
            if clean["Group_ID"] or clean["Group_URL"]:
                rows.append(clean)
    except (OSError, csv.Error):
        return rows
    return rows


def save_groups_csv(path: Path, rows: list[dict[str, str]]) -> None:
    try:
        _write_csv_atomic(Path(path), GROUP_FIELDS, rows)
    except PermissionError:
        print(f"  [Warn] {Path(path).name} is locked (open in Excel?) — skipping metadata write and continuing.", flush=True)


def merge_groups(existing: list[dict[str, str]], discovered: list[dict[str, str]]) -> tuple[list[dict[str, str]], int]:
    merged: list[dict[str, str]] = [{k: str(r.get(k) or "").strip() for k in GROUP_FIELDS} for r in existing]
    by_id: dict[str, dict[str, str]] = {}
    for row in merged:
        gid = row.get("Group_ID") or dumptruck_safety.normalize_fb_group_url(row.get("Group_URL", ""))[0]
        if gid:
            row["Group_ID"] = gid
            by_id[gid.lower()] = row

    added = 0
    for item in discovered:
        gid, canon = dumptruck_safety.normalize_fb_group_url(item.get("Group_URL", ""))
        if not gid:
            continue
        key = gid.lower()
        if key in by_id:
            cur = by_id[key]
            if not cur["Group_Name"] and item.get("Group_Name"):
                cur["Group_Name"] = str(item["Group_Name"]).strip()
            if not cur["Member_Count"] and item.get("Member_Count"):
                cur["Member_Count"] = str(item["Member_Count"]).strip()
            if not cur["Privacy"] and item.get("Privacy"):
                cur["Privacy"] = str(item["Privacy"]).strip()
            continue
        source = str(item.get("Source") or "search").strip()
        g_name = str(item.get("Group_Name") or gid).strip()
        if source not in ("seed", "manual"):
            rel_ok, _ = dumptruck_safety.is_relevant_dumptruck_group(g_name, canon)
            if not rel_ok:
                continue
        new_row = {k: "" for k in GROUP_FIELDS}
        new_row.update(
            {
                "Group_ID": gid,
                "Group_Name": g_name,
                "Group_URL": canon,
                "Source": source,
                "Member_Count": str(item.get("Member_Count") or "").strip(),
                "Privacy": str(item.get("Privacy") or "Unknown").strip(),
                "Status": str(item.get("Status") or "Active").strip(),
                "Matching_Posts_Found": str(item.get("Matching_Posts_Found") or "0").strip(),
                "Notes": str(item.get("Notes") or "").strip(),
            }
        )
        merged.append(new_row)
        by_id[key] = new_row
        added += 1
    # Prioritize direct Dump Truck / Rental / Hauling groups first so search hits goldmines immediately
    def _group_priority(r: dict[str, str]) -> int:
        nm = (r.get("Group_Name") or "").lower()
        if ("dump" in nm) and any(k in nm for k in ("rent", "hauling", "10", "18")):
            return 0
        if "dump" in nm:
            return 1
        if "heavy equipment" in nm or "hauling" in nm:
            return 2
        return 3

    merged.sort(key=_group_priority)
    return merged, added


def load_leads_csv(path: Path = DEFAULT_LEADS_CSV) -> list[dict[str, str]]:
    p = Path(path)
    if not p.exists():
        return []
    rows: list[dict[str, str]] = []
    try:
        reader = csv.DictReader(io.StringIO(_read_csv_sanitized(p)))
        for row in reader:
            clean = {k: str(row.get(k) or "").strip() for k in LEAD_FIELDS}
            if clean["Operator_Name"] or clean["Post_URL"]:
                rows.append(clean)
    except (OSError, csv.Error):
        return rows
    return rows


def save_leads_csv(path: Path, rows: list[dict[str, str]]) -> None:
    normalized: list[dict[str, str]] = []
    for idx, r in enumerate(rows, start=1):
        out = {k: str(r.get(k) or "").strip() for k in LEAD_FIELDS}
        if not out["Rank"]:
            out["Rank"] = str(idx)
        normalized.append(out)
    _write_csv_atomic(Path(path), LEAD_FIELDS, normalized)


def _active_account_label(profile_dir: str | Path | None = None) -> str:
    """Return a short human-readable label for the active Chrome Facebook profile (e.g. 'fb-account-2')."""
    p = resolve_profile_dir(profile_dir)
    name = p.name.strip()
    if not name or name.lower() == "chrome-dumptruck-fb-profile":
        return "fb-account-1"
    return name[:40]


def _tag_notes_with_account(notes: str, account_label: str) -> str:
    tag = f"[via {account_label}]"
    clean = re.sub(r"\s*\[via [^\]]+\]", "", notes or "").strip()
    return f"{tag} {clean}".strip()


def _clean_operator_name(name: str) -> str:
    """Strip stray surrounding/trailing quotes and noise punctuation from scraped FB Page/Author names."""
    s = re.sub(r"\s+", " ", str(name or "")).strip()
    s = re.sub(r'^["\'\u201c\u201d\.\s]+', "", s)
    s = re.sub(r'["\'\u201c\u201d]+(?:\s*\.+)?\s*$', "", s)
    s = s.rstrip(".,;:- ").strip()
    return s


def _extract_numeric_profile_id(profile_url: str) -> str:
    raw = str(profile_url or "").strip()
    m = re.search(r"(?:profile\.php\?id=|/marketplace/profile/|/groups/[^/]+/user/)(\d{6,})", raw, re.I)
    return m.group(1) if m else ""


def release_stale_pending_claims(
    leads_csv: Path = DEFAULT_LEADS_CSV,
    state_path: Path = dumptruck_state.DEFAULT_STATE_FILE,
) -> int:
    """Release stale local `claimed_posts` entries for rows that are still Pending in CSV (never touches Contacted/Quoted)."""
    leads = load_leads_csv(leads_csv)
    state = dumptruck_state.load_state(state_path)
    claimed = state.setdefault("claimed_posts", {})
    released = 0
    for row in leads:
        if (row.get("Outreach_Status") or "Pending").strip() == "Pending":
            pk = _make_post_key(row)
            if pk in claimed:
                del claimed[pk]
                released += 1
    if released:
        dumptruck_state.save_state(state, state_path)
    return released


def retry_failed_leads(
    leads_csv: Path = DEFAULT_LEADS_CSV,
    state_path: Path = dumptruck_state.DEFAULT_STATE_FILE,
    *,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Reset Failed/Restricted leads back to Pending and release ONLY their local + cloud claim locks (plus stale Pending locks)."""
    leads_csv = Path(leads_csv)
    state_path = Path(state_path)
    root = Path(base_dir) if base_dir else (state_path.parent.parent if state_path.parent.name.lower() == "data" else state_path.parent)
    leads = load_leads_csv(leads_csv)
    state = dumptruck_state.load_state(state_path)
    claimed = state.setdefault("claimed_posts", {})

    protected_statuses = {"Contacted", "Replied", "Quoted", "Booked"}
    reset_rows: list[dict[str, str]] = []
    stale_unlocked = 0
    for row in leads:
        st = (row.get("Outreach_Status") or "Pending").strip()
        dm_st = (row.get("DM_Status") or "").strip()
        pk = _make_post_key(row)
        is_failed = st in ("Failed", "Restricted") or (dm_st == "Restricted" and st not in protected_statuses)
        if is_failed:
            row["Outreach_Status"] = "Pending"
            if (row.get("Comment_Status") or "").strip() != "Sent":
                row["Comment_Status"] = "Pending"
            if dm_st != "Sent":
                row["DM_Status"] = "Pending"
            if pk in claimed:
                del claimed[pk]
            reset_rows.append(row)
        elif st == "Pending" and pk in claimed:
            del claimed[pk]
            stale_unlocked += 1

    if reset_rows or stale_unlocked:
        if reset_rows:
            save_leads_csv(leads_csv, leads)
        dumptruck_state.save_state(state, state_path)

    cloud_reset = dumptruck_hub_client.release_failed_leads(base_dir=root)
    return {
        "ok": True,
        "reset_count": len(reset_rows),
        "stale_unlocked": stale_unlocked,
        "cloud_reset": cloud_reset,
        "operators": [r.get("Operator_Name", "") for r in reset_rows],
    }


def _normalize_ph_phone(phone: str) -> str:
    digits = re.sub(r"[^0-9]", "", str(phone or ""))
    if digits.startswith("639") and len(digits) == 12:
        digits = "0" + digits[2:]
    if len(digits) == 11 and digits.startswith("09"):
        return digits
    return ""


def _canonical_profile_url(url: str) -> str:
    norm = dumptruck_safety.normalize_fb_post_url(url)
    if not norm:
        return ""
    m_mkt = re.search(r"/marketplace/profile/(\d+)", norm, re.I)
    if m_mkt:
        return f"https://www.facebook.com/profile.php?id={m_mkt.group(1)}"
    m_grp = re.search(r"/groups/[^/]+/user/(\d+)", norm, re.I)
    if m_grp:
        return f"https://www.facebook.com/profile.php?id={m_grp.group(1)}"
    return norm


def merge_lead(rows: list[dict[str, str]], candidate: dict[str, Any]) -> bool:
    norm_post = dumptruck_safety.normalize_fb_post_url(str(candidate.get("Post_URL") or ""))
    op_name = _clean_operator_name(str(candidate.get("Operator_Name") or ""))
    author_url = _canonical_profile_url(str(candidate.get("Author_Profile_URL") or ""))
    cand_phone = _normalize_ph_phone(str(candidate.get("Phone_Number") or ""))
    if not op_name and not norm_post:
        return False

    op_low = op_name.lower()
    is_generic_op = op_low in ("", "facebook operator", "anonymous participant", "group member")

    for existing in rows:
        ex_post = dumptruck_safety.normalize_fb_post_url(existing.get("Post_URL", ""))
        if norm_post and ex_post and norm_post.lower() == ex_post.lower():
            return False
        ex_author = _canonical_profile_url(existing.get("Author_Profile_URL", ""))
        if author_url and ex_author and author_url.lower() == ex_author.lower():
            return False
        ex_op = (existing.get("Operator_Name") or "").strip().lower()
        if not is_generic_op and ex_op and ex_op == op_low:
            return False
        ex_phone = _normalize_ph_phone(existing.get("Phone_Number", ""))
        if cand_phone and ex_phone and cand_phone == ex_phone:
            return False

    today = datetime.date.today().isoformat()
    new_row = {k: "" for k in LEAD_FIELDS}
    for k in LEAD_FIELDS:
        if k in candidate and candidate[k] is not None:
            new_row[k] = str(candidate[k]).strip()
    new_row["Rank"] = str(len(rows) + 1)
    new_row["Operator_Name"] = op_name or "Facebook Operator"
    if norm_post:
        new_row["Post_URL"] = norm_post
    if author_url:
        new_row["Author_Profile_URL"] = author_url
    new_row["Outreach_Status"] = new_row["Outreach_Status"] or "Pending"
    new_row["Comment_Status"] = new_row["Comment_Status"] or "Pending"
    new_row["DM_Status"] = new_row["DM_Status"] or "Pending"
    new_row["Date_Found"] = new_row["Date_Found"] or today
    rows.append(new_row)
    return True


def match_thread_to_lead(
    thread_id: str,
    display_name: str,
    rows: list[dict[str, str]],
    state: dict[str, Any],
) -> dict[str, str] | None:
    """Strict allowlist matcher: ONLY returns a lead row tracked in `dumptruck_shortlist.csv`."""
    tid = str(thread_id or "").strip()
    if tid:
        for r in rows:
            if (r.get("Messenger_Thread_ID") or "").strip() == tid:
                return r
        mapped_name = (state.get("thread_to_lead") or {}).get(tid, "")
        if mapped_name:
            for r in rows:
                if (r.get("Operator_Name") or "").strip().lower() == mapped_name.lower():
                    return r

    disp = (display_name or "").strip()
    if disp and len(disp) >= 3:
        for r in rows:
            # Never auto-match uncontacted Pending leads by name alone (protects personal chats!)
            if (r.get("Outreach_Status") or "") not in ("Contacted", "Replied", "Quoted"):
                continue
            op = (r.get("Operator_Name") or "").strip()
            if not op:
                continue
            if op.lower() == disp.lower() or dumptruck_safety.is_duplicate_operator(op, disp):
                return r
    return None


def apply_extracted_quote(row: dict[str, str], quote: dict[str, str]) -> bool:
    """Non-destructively merge extracted PHP rates and rental terms into a lead CSV row."""
    changed = False
    fields = (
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
    )
    for k in fields:
        val = str(quote.get(k) or "").strip()
        if val and not (row.get(k) or "").strip():
            row[k] = val
            changed = True

    has_rate = any(
        (row.get(k) or "").strip()
        for k in ("Rate_PHP_Per_Month", "Rate_PHP_Per_Day", "Rate_PHP_Per_Trip", "Rate_PHP_Per_CBM")
    )
    if has_rate and (row.get("Outreach_Status") or "") not in ("Quoted", "Booked"):
        row["Outreach_Status"] = "Quoted"
        changed = True
    return changed


def grade_rental_lead(row: dict[str, Any], target_php: int = TARGET_PRICE_PHP) -> dict[str, Any]:
    """Grade a 10W >=18 CBM dump truck rental lead against the <= PHP 15,000 target price.

    Priority tiers:
      - tier1_best: capacity > 18 CBM AND effective rate <= PHP 15,000 (bigger capacity + cheaper = best value!)
      - on_target:  capacity >= 18 CBM AND effective rate <= PHP 15,000
      - negotiate:  effective rate > PHP 15,000 (keep lead & negotiate down toward <= PHP 15,000)
      - pending:    no PHP rate captured yet
    """
    cap_raw = str(row.get("Truck_Capacity_CBM") or "")
    m_cap = re.search(r"\d+", cap_raw)
    cbm = int(m_cap.group(0)) if m_cap else 0

    rate_val: int | None = None
    compare_val: int | None = None
    rate_unit = ""
    for col, unit in (
        ("Rate_PHP_Per_Day", "day"),
        ("Rate_PHP_Per_Trip", "trip"),
        ("Rate_PHP_Per_Month", "month"),
    ):
        raw = re.sub(r"[^0-9]", "", str(row.get(col) or ""))
        if raw:
            rate_val = int(raw)
            rate_unit = unit
            # Monthly rentals in PH (~26 workdays/mo) convert to daily equivalent for the <=15k/day check
            compare_val = int(round(rate_val / 26)) if (unit == "month" and rate_val > target_php) else rate_val
            break

    if rate_val is None or compare_val is None:
        return {
            "tier": "pending",
            "within_budget": False,
            "effective_rate_php": None,
            "rate_unit": "",
            "capacity_cbm": cbm,
            "label": "Pending quote",
        }

    within = compare_val <= target_php
    if within and cbm > MIN_CAPACITY_CBM:
        return {
            "tier": "tier1_best",
            "within_budget": True,
            "effective_rate_php": rate_val,
            "rate_unit": rate_unit,
            "capacity_cbm": cbm,
            "label": f"Best Value ({cbm} CBM <= ₱15k)",
        }
    if within:
        return {
            "tier": "on_target",
            "within_budget": True,
            "effective_rate_php": rate_val,
            "rate_unit": rate_unit,
            "capacity_cbm": cbm,
            "label": "On Target (<= ₱15k)",
        }
    return {
        "tier": "negotiate",
        "within_budget": False,
        "effective_rate_php": rate_val,
        "rate_unit": rate_unit,
        "capacity_cbm": cbm,
        "label": "Above ₱15k — Negotiate",
    }


def missing_quote_fields(row: dict[str, str]) -> list[str]:
    missing: list[str] = []
    has_rate = any(
        (row.get(k) or "").strip()
        for k in ("Rate_PHP_Per_Month", "Rate_PHP_Per_Day", "Rate_PHP_Per_Trip", "Rate_PHP_Per_CBM")
    )
    if not has_rate:
        missing.append("Rate")
    if not (row.get("Truck_Capacity_CBM") or "").strip():
        missing.append("Truck_Capacity_CBM")
    if not (row.get("Driver_Included") or "").strip():
        missing.append("Driver_Included")
    if not (row.get("Fuel_Included") or "").strip():
        missing.append("Fuel_Included")
    if not (row.get("Unit_Count") or "").strip():
        missing.append("Unit_Count")
    if not (row.get("Location") or "").strip():
        missing.append("Location")
    return missing


# ---------- Facebook DOM Helpers (Zero Regex Literals Inside JS) ----------


async def _dismiss_fb_scam_modal(cdp: CDPSession) -> bool:
    """Dismiss Facebook's 'Review account info carefully' or cookie/notification modals if present."""
    js = """(function(){
      var btns = Array.prototype.slice.call(document.querySelectorAll('div[role="button"], button'));
      for (var i = 0; i < btns.length; i++) {
        var t = (btns[i].innerText || '').trim().toLowerCase();
        if (t === 'dismiss' || t === 'not now' || t === 'close') {
          var dialog = btns[i].closest('div[role="dialog"]');
          if (dialog) {
            var dt = (dialog.innerText || '').toLowerCase();
            if (dt.indexOf('review account info') !== -1 || dt.indexOf('scam') !== -1 || dt.indexOf('notifications') !== -1) {
              btns[i].click();
              return true;
            }
          }
        }
      }
      return false;
    })()"""
    try:
        return bool(await cdp.eval(js))
    except Exception:
        return False


async def _extract_groups_from_page(cdp: CDPSession, source: str) -> list[dict[str, str]]:
    js = """(function(){
      var out = [];
      var seen = {};
      var links = Array.prototype.slice.call(document.querySelectorAll('a[href*="/groups/"]'));
      for (var i = 0; i < links.length; i++) {
        var href = links[i].href || '';
        if (href.indexOf('/groups/') === -1) continue;
        if (href.indexOf('/posts/') !== -1 || href.indexOf('/permalink/') !== -1 || href.indexOf('/user/') !== -1) continue;
        var after = href.split('/groups/')[1] || '';
        var slug = after.split('/')[0].split('?')[0];
        if (!slug || slug === 'feed' || slug === 'discover' || slug === 'joins' || slug === 'search' || slug === 'create') continue;
        var key = slug.toLowerCase();
        if (seen[key]) continue;
        var name = (links[i].innerText || '').trim().split('\\n')[0].trim();
        if (!name || name.length < 3 || name.toLowerCase() === 'visit' || name.toLowerCase() === 'join') continue;
        var card = links[i].closest('div[role="article"], div[role="listitem"], div');
        var cardText = card ? (card.innerText || '') : '';
        var privacy = cardText.toLowerCase().indexOf('private') !== -1 ? 'Private' : (cardText.toLowerCase().indexOf('public') !== -1 ? 'Public' : 'Unknown');
        var members = '';
        var lines = cardText.split('\\n');
        for (var j = 0; j < lines.length; j++) {
          var l = lines[j].toLowerCase();
          if (l.indexOf('member') !== -1) { members = lines[j].trim().slice(0, 40); break; }
        }
        seen[key] = true;
        out.push({ Group_Name: name.slice(0, 120), Group_URL: 'https://www.facebook.com/groups/' + slug + '/', Member_Count: members, Privacy: privacy });
      }
      return out;
    })()"""
    raw = await cdp.eval(js)
    items: list[dict[str, str]] = []
    if isinstance(raw, list):
        for g in raw:
            if isinstance(g, dict) and g.get("Group_URL"):
                g["Source"] = source
                items.append({k: str(v or "") for k, v in g.items()})
    return items


def normalize_scraped_post(raw_post: dict[str, Any], default_group_name: str = "", default_group_url: str = "") -> dict[str, str]:
    """Normalize a raw scraped Facebook card into canonical post/group/profile/thread fields."""
    gid, group_url = dumptruck_safety.normalize_fb_group_url(str(raw_post.get("group_url") or default_group_url))
    if not group_url:
        group_url = default_group_url
        gid, _ = dumptruck_safety.normalize_fb_group_url(group_url)

    post_url = dumptruck_safety.normalize_fb_post_url(str(raw_post.get("post_url") or ""))
    pcb_id = re.sub(r"[^0-9]", "", str(raw_post.get("pcb_id") or ""))
    if not post_url and pcb_id and gid:
        post_url = f"https://www.facebook.com/groups/{gid}/posts/{pcb_id}"

    raw_author_url = str(raw_post.get("author_profile_url") or "")
    author_url = _canonical_profile_url(raw_author_url)
    profile_uid = ""
    m_grp_user = re.search(r"/(?:groups/[^/]+/user|marketplace/profile)/(\d+)", raw_author_url, re.I)
    if m_grp_user:
        profile_uid = m_grp_user.group(1)
        author_url = f"https://www.facebook.com/profile.php?id={profile_uid}"
    else:
        m_prof_id = re.search(r"profile\.php\?id=(\d+)", author_url)
        if m_prof_id:
            profile_uid = m_prof_id.group(1)

    return {
        "post_url": post_url,
        "group_url": group_url,
        "group_name": str(raw_post.get("group_name") or default_group_name).strip(),
        "author_name": str(raw_post.get("author_name") or "").strip(),
        "author_profile_url": author_url,
        "profile_uid": profile_uid,
        "messenger_thread_id": "",
        "post_text": str(raw_post.get("post_text") or "").strip(),
    }


async def _extract_posts_from_page(cdp: CDPSession, default_group_name: str = "", default_group_url: str = "") -> list[dict[str, str]]:
    # Click "See more" buttons inside both aria-posinset cards and role="article" cards so full specs are visible
    expand_js = """(function(){
      var btns = Array.prototype.slice.call(document.querySelectorAll('[aria-posinset] div[role="button"], div[role="article"] div[role="button"]'));
      var clicked = 0;
      for (var i = 0; i < btns.length && clicked < 14; i++) {
        var t = (btns[i].innerText || '').trim().toLowerCase();
        if (t === 'see more') { btns[i].click(); clicked++; }
      }
      return clicked;
    })()"""
    try:
        await cdp.eval(expand_js)
        await asyncio.sleep(0.9)
    except Exception:
        pass

    extract_js = """(function(){
      var nodes = Array.prototype.slice.call(document.querySelectorAll('div[role="feed"] [aria-posinset], [aria-posinset], div[role="article"]'));
      var out = [];
      var seenEl = [];
      var seenKey = {};
      for (var i = 0; i < nodes.length; i++) {
        var card = nodes[i];
        if (seenEl.indexOf(card) !== -1) continue;
        seenEl.push(card);
        var cardAria = (card.getAttribute('aria-label') || '').toLowerCase();
        if (cardAria.indexOf('comment by') === 0 || cardAria.indexOf('reply by') === 0) continue;
        var msgEl = card.querySelector('div[data-ad-preview="message"], div[data-ad-comet-preview="message"]');
        var msgTxt = msgEl ? (msgEl.innerText || '').trim() : '';
        var dirParts = [];
        if (msgTxt.length < 20) {
          var dirEls = Array.prototype.slice.call(card.querySelectorAll('div[dir="auto"]'));
          for (var d = 0; d < dirEls.length; d++) {
            var dt = (dirEls[d].innerText || '').trim();
            if (dt.length >= 4 && dt !== 'Facebook' && dirParts.indexOf(dt) === -1) dirParts.push(dt);
          }
        }
        var dirTxt = dirParts.join('\\n').trim();
        var fullLines = (card.innerText || '').split('\\n').filter(function(ln){ return ln.trim() !== 'Facebook'; });
        var fullTxt = fullLines.join('\\n').trim();
        var txt = (msgTxt.length >= 20) ? msgTxt : ((dirTxt.length >= 25) ? dirTxt : fullTxt);
        // Level 1 Photo / Flyer Alt-Text OCR: extract Facebook's auto-OCR "text that says '...'" from card images
        var imgs = Array.prototype.slice.call(card.querySelectorAll('img[alt]'));
        var ocrParts = [];
        for (var m = 0; m < imgs.length; m++) {
          var alt = (imgs[m].getAttribute('alt') || '').trim();
          var lowAlt = alt.toLowerCase();
          if (alt.length >= 16 && (lowAlt.indexOf('text that says') !== -1 || lowAlt.indexOf('dump') !== -1 || lowAlt.indexOf('truck') !== -1 || lowAlt.indexOf('rent') !== -1)) {
            if (ocrParts.indexOf(alt) === -1) ocrParts.push(alt);
          }
        }
        if (ocrParts.length) {
          txt = (txt ? txt + '\\n' : '') + '[IMAGE_OCR] ' + ocrParts.join(' | ');
        }
        if (txt.length < 25) continue;

        var postUrl = '';
        var pcbId = '';
        var groupUrl = '';
        var groupName = '';
        var authorUrl = '';
        var authorName = '';
        var links = Array.prototype.slice.call(card.querySelectorAll('a[href]'));
        for (var j = 0; j < links.length; j++) {
          var h = links[j].href || '';
          var lt = (links[j].innerText || '').trim();
          var al = (links[j].getAttribute('aria-label') || '').trim();
          if (!postUrl && h.indexOf('/search/posts') === -1 && (h.indexOf('/posts/') !== -1 || h.indexOf('/permalink/') !== -1 || h.indexOf('story_fbid=') !== -1)) {
            postUrl = h;
          }
          if (h.indexOf('set=gm.') !== -1) {
            var afterGm = h.split('set=gm.')[1] || '';
            var gmVal = afterGm.split('&')[0].split('/')[0];
            if (gmVal) pcbId = gmVal;
          }
          if (!pcbId && h.indexOf('set=pcb.') !== -1) {
            var afterPcb = h.split('set=pcb.')[1] || '';
            var pcbVal = afterPcb.split('&')[0].split('/')[0];
            if (pcbVal && pcbVal.indexOf('122') !== 0) pcbId = pcbVal;
          }
          if (!groupUrl && h.indexOf('idorvanity=') !== -1) {
            var afterIdor = h.split('idorvanity=')[1] || '';
            var idorSlug = afterIdor.split('&')[0].split('/')[0];
            if (idorSlug && idorSlug.length >= 3) groupUrl = 'https://www.facebook.com/groups/' + idorSlug + '/';
          }
          if (!groupUrl && h.indexOf('/groups/') !== -1 && h.indexOf('/posts/') === -1 && h.indexOf('/permalink/') === -1 && h.indexOf('/user/') === -1 && h.indexOf('/search/') === -1) {
            groupUrl = h;
            if (lt && lt.length > 2) groupName = lt.split('\\n')[0].trim();
            else if (al && al.length > 2) groupName = al;
          }
          if (!authorName) {
            var candName = (lt && lt.length >= 2 && lt.length <= 80) ? lt.split('\\n')[0].trim() : ((al && al.length >= 2 && al.length <= 80) ? al : '');
            var lowLt = candName.toLowerCase();
            var isNoise = (!candName || lowLt === 'just now' || lowLt === 'yesterday' || lowLt === 'watch' || lowLt === 'active now' || lowLt === 'verified account' || lowLt.indexOf('online status') !== -1 || lowLt.indexOf('profile picture') !== -1 || lowLt.indexOf('may be an image') !== -1 || lowLt.indexOf('no photo') !== -1 || (lowLt.length <= 4 && (lowLt.indexOf('h') !== -1 || lowLt.indexOf('m') !== -1 || lowLt.indexOf('d') !== -1 || lowLt.indexOf('w') !== -1)));
            var isGrpUser = (h.indexOf('/groups/') !== -1 && h.indexOf('/user/') !== -1);
            var badHref = (h.indexOf('/groups/') !== -1 || h.indexOf('/photo') !== -1 || h.indexOf('/hashtag/') !== -1 || h.indexOf('/permalink') !== -1 || h.indexOf('/story.php') !== -1 || h.indexOf('/posts/') !== -1 || h.indexOf('/watch') !== -1 || h.indexOf('/reel') !== -1 || h.indexOf('/events') !== -1 || h.indexOf('/share') !== -1 || h.indexOf('/search/') !== -1);
            var isProfile = !isNoise && (isGrpUser || h.indexOf('profile.php') !== -1 || (h.indexOf('facebook.com/') !== -1 && !badHref));
            if (isProfile) {
              authorName = candName;
              authorUrl = h;
            }
          }
        }
        var key = postUrl || pcbId || (authorName + '|' + txt.slice(0, 80));
        if (seenKey[key]) continue;
        seenKey[key] = true;
        out.push({
          post_url: postUrl,
          pcb_id: pcbId,
          group_url: groupUrl,
          group_name: groupName,
          author_name: authorName,
          author_profile_url: authorUrl,
          post_text: txt.slice(0, 1800)
        });
      }
      return out;
    })()"""
    raw = await cdp.eval(extract_js)
    posts: list[dict[str, str]] = []
    if isinstance(raw, list):
        for p in raw:
            if not isinstance(p, dict):
                continue
            posts.append(normalize_scraped_post(p, default_group_name=default_group_name, default_group_url=default_group_url))
    return posts


async def _scroll_and_extract_posts(
    cdp: CDPSession,
    *,
    scrolls: int = 3,
    default_group_name: str = "",
    default_group_url: str = "",
) -> list[dict[str, str]]:
    """Collect posts incrementally across scroll steps, replacing truncated 'See more' cards with expanded text."""
    collected: list[dict[str, str]] = []
    by_key: dict[str, int] = {}
    for step in range(max(1, scrolls) + 1):
        batch = await _extract_posts_from_page(
            cdp, default_group_name=default_group_name, default_group_url=default_group_url
        )
        for p in batch:
            txt = p.get("post_text") or ""
            # Group truncated & expanded versions of the same card under one stable key
            key = p.get("post_url") or f"{(p.get('author_name') or '').lower()}|{txt[:48].lower()}"
            if key in by_key:
                prev_idx = by_key[key]
                prev_txt = collected[prev_idx].get("post_text") or ""
                # Upgrade truncated card ("... See more") whenever a longer/expanded version arrives
                if len(txt) > len(prev_txt) or ("see more" in prev_txt.lower() and "see more" not in txt.lower()):
                    collected[prev_idx] = p
                continue
            by_key[key] = len(collected)
            collected.append(p)
        if step < max(1, scrolls):
            await cdp.scroll_feed(steps=1, pause_s=2.0)
    return collected


# ---------- CLI Command Runners ----------


def run_launch(args: argparse.Namespace) -> int:
    port = int(args.port)
    pdir = resolve_profile_dir(getattr(args, "profile_dir", ""))
    pdir.mkdir(parents=True, exist_ok=True)
    bridge_url, masked = dumptruck_proxy.ensure_proxy_bridge_running(base_dir=BASE_DIR)
    try:
        tab = get_active_tab(port)
        print(f"[OK] Dedicated Facebook Chrome already ONLINE on port {port} ({tab.get('url', '')})")
        return 0
    except Exception:
        pass
    chrome = find_chrome_exe()
    cmd = _build_chrome_launch_cmd(chrome, pdir, port, FACEBOOK_HOME_URL, proxy_bridge_url=bridge_url)
    _spawn_detached_chrome(cmd)
    if bridge_url:
        print(f"[Proxy] Loopback bridge active: {bridge_url} -> {masked}")
    print(f"[OK] Launched dedicated Facebook Chrome on port {port} (profile: {pdir})")
    print("     Sign in to your Facebook account once in that window, then run `check-login`.")
    return 0


def run_status(args: argparse.Namespace) -> int:
    port = int(args.port)
    groups = load_groups_csv(Path(getattr(args, "groups_csv", DEFAULT_GROUPS_CSV)))
    leads = load_leads_csv(Path(getattr(args, "csv", DEFAULT_LEADS_CSV)))
    state = dumptruck_state.load_state(Path(getattr(args, "state_path", dumptruck_state.DEFAULT_STATE_FILE)))

    try:
        tabs = cdp_get_json(port, "/json/list")
        pages = [t for t in tabs if t.get("type") == "page"]
        print(f"Chrome CDP (:{port}): ONLINE ({len(pages)} tab(s))")
        for t in pages[:4]:
            print(f"  - {t.get('title', '(untitled)')[:60]} | {t.get('url', '')[:80]}")
    except Exception:
        print(f"Chrome CDP (:{port}): OFFLINE (run `launch` first)")

    base_dir = _resolve_base_dir(args)
    paused, why = dumptruck_safety.is_automation_paused(base_dir, state)
    print(f"Automation Gate: {'PAUSED (' + why + ')' if paused else 'ACTIVE'}")

    active_groups = sum(1 for g in groups if (g.get("Status") or "Active").lower() == "active")
    print(f"Facebook Groups ({DEFAULT_GROUPS_CSV.name}): {len(groups)} total ({active_groups} active)")

    counts: dict[str, int] = {}
    for r in leads:
        st = (r.get("Outreach_Status") or "Unknown").strip()
        counts[st] = counts.get(st, 0) + 1
    summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "empty"
    print(f"18 CBM Rental Leads ({DEFAULT_LEADS_CSV.name}): {len(leads)} total ({summary})")
    print(f"Needs Human Queue: {len(state.get('needs_human') or [])}")
    return 0


async def run_check_login(args: argparse.Namespace) -> int:
    port = int(args.port)
    state_path = Path(getattr(args, "state_path", dumptruck_state.DEFAULT_STATE_FILE))
    state = dumptruck_state.load_state(state_path)
    try:
        tab = get_active_tab(port)
    except Exception as exc:
        print(f"[OFFLINE] Chrome :{port} not reachable ({exc}). Run `launch` first.")
        return 1

    async with CDPSession(tab["webSocketDebuggerUrl"]) as cdp:
        url, txt = await cdp.page_url_and_text()
        if "facebook.com" not in url.lower():
            url = await cdp.navigate(FACEBOOK_HOME_URL, wait_s=3.5)
            url, txt = await cdp.page_url_and_text()
        gate = _handle_fb_gate(state, url, page_text=txt, context="check-login", state_path=state_path)
        if gate:
            return 2 if gate == "checkpoint" else 1

    # Logged in cleanly: auto-clear login-only cooldown (never clears checkpoint lock)
    if str(state.get("pause_reason") or "").startswith("facebook_login"):
        ok, msg = dumptruck_state.clear_cooldown_safe(state, force=False)
        if ok:
            dumptruck_state.save_state(state, state_path)
            print(f"[OK] Facebook signed in on Chrome :{port} ({msg})")
            return 0
    print(f"[OK] Facebook signed in on Chrome :{port} ({url[:70]})")
    return 0


async def run_discover_groups(args: argparse.Namespace) -> tuple[int, str]:
    port = int(args.port)
    groups_csv = Path(getattr(args, "groups_csv", DEFAULT_GROUPS_CSV))
    groups_txt = Path(getattr(args, "groups_txt", DEFAULT_GROUPS_TXT))
    state_path = Path(getattr(args, "state_path", dumptruck_state.DEFAULT_STATE_FILE))
    lock_path = Path(getattr(args, "lock_path", dumptruck_lock.DEFAULT_LOCK_FILE))
    max_queries = int(getattr(args, "max_queries", 4))
    scrolls = int(getattr(args, "scrolls", 3))
    include_joined = not bool(getattr(args, "no_joined", False))

    seed_urls, seed_queries = load_seed_groups_and_queries(groups_txt)
    existing = load_groups_csv(groups_csv)
    seed_items = [{"Group_URL": u, "Group_Name": "", "Source": "seed"} for u in seed_urls]
    existing, seed_added = merge_groups(existing, seed_items)
    if seed_added:
        save_groups_csv(groups_csv, existing)

    if getattr(args, "seed_only", False):
        print(f"[Discover] Seed-only sync complete: +{seed_added} from {groups_txt.name} (total {len(existing)})")
        return seed_added, ""

    state = dumptruck_state.load_state(state_path)
    prot_cd, prot_why = dumptruck_state.is_protected_cooldown_active(state)
    if prot_cd and not getattr(args, "ignore_pause", False):
        print(f"[Discover] Skipped (protected cooldown active: {prot_why})")
        return seed_added, f"cooldown active: {prot_why}"

    with dumptruck_lock.cdp_lock("discover-groups", lock_file=lock_path) as acquired:
        if not acquired:
            print("[Discover] Skipped: Chrome :9227 lock held by another job.")
            return 0, "locked"

        tab = ensure_chrome_online(port, profile_dir=resolve_profile_dir(getattr(args, "profile_dir", "")))
        discovered: list[dict[str, str]] = []
        stop_reason = ""

        async with CDPSession(tab["webSocketDebuggerUrl"]) as cdp:
            if include_joined:
                url = await cdp.navigate(FACEBOOK_JOINS_URL, wait_s=4.0)
                url, txt = await cdp.page_url_and_text()
                gate = _handle_fb_gate(state, url, page_text=txt, context="groups/joins", state_path=state_path)
                if gate:
                    return seed_added, gate
                await cdp.scroll_feed(steps=scrolls, pause_s=2.0)
                joined = await _extract_groups_from_page(cdp, source="joined")
                discovered.extend(joined)
                print(f"  [Joined Groups] Found {len(joined)} joined groups.")

            custom_q = (getattr(args, "query", "") or "").strip()
            queries_to_run = [custom_q] if custom_q else seed_queries[:max_queries]
            for q in queries_to_run:
                enc = urllib.parse.quote(q)
                search_url = f"https://www.facebook.com/search/groups/?q={enc}"
                url = await cdp.navigate(search_url, wait_s=4.0)
                url, txt = await cdp.page_url_and_text()
                gate = _handle_fb_gate(state, url, page_text=txt, context=f"search/groups:{q}", state_path=state_path)
                if gate:
                    stop_reason = gate
                    break
                await cdp.scroll_feed(steps=scrolls, pause_s=2.2)
                found = await _extract_groups_from_page(cdp, source=f"search:{q[:32]}")
                discovered.extend(found)
                print(f"  [Group Search '{q}'] Found {len(found)} candidate groups.")
                await asyncio.sleep(random.uniform(2.0, 4.0))

        merged, newly_added = merge_groups(existing, discovered)
        save_groups_csv(groups_csv, merged)
        base_dir = _resolve_base_dir(args)
        if merged:
            dumptruck_hub_client.push_groups(merged, base_dir=base_dir)
        total_added = seed_added + newly_added
        print(f"[Discover] Complete: +{total_added} new Facebook groups (total {len(merged)} in {groups_csv.name})")
        return total_added, stop_reason


async def _extract_pages_from_search(cdp: CDPSession) -> list[dict[str, str]]:
    """Extract PH dump-truck rental Facebook Business Pages from facebook.com/search/pages/?q=..."""
    js = """(function(){
      var cards = Array.prototype.slice.call(document.querySelectorAll('div[role="article"], div[role="feed"] [aria-posinset], [aria-posinset]'));
      var out = [];
      var seen = {};
      for (var i = 0; i < cards.length; i++) {
        var card = cards[i];
        var txt = (card.innerText || '').trim();
        if (txt.length < 15) continue;
        var links = Array.prototype.slice.call(card.querySelectorAll('a[href]'));
        var pageUrl = '';
        var pageName = '';
        for (var j = 0; j < links.length; j++) {
          var h = links[j].href || '';
          var lt = (links[j].innerText || '').trim().split('\\n')[0].trim();
          var bad = (h.indexOf('/groups/') !== -1 || h.indexOf('/search/') !== -1 || h.indexOf('/photo') !== -1 || h.indexOf('/watch') !== -1 || h.indexOf('/reel') !== -1 || h.indexOf('/events') !== -1 || h.indexOf('/hashtag/') !== -1);
          if (!bad && h.indexOf('facebook.com/') !== -1 && lt.length >= 3 && lt.length <= 90) {
            var low = lt.toLowerCase();
            if (low === 'message' || low === 'like' || low === 'follow' || low === 'see more') continue;
            pageUrl = h;
            pageName = lt;
            break;
          }
        }
        if (!pageUrl || !pageName) continue;
        var key = pageUrl.split('?')[0].toLowerCase();
        if (seen[key]) continue;
        seen[key] = true;
        out.push({
          post_url: '',
          group_url: '',
          group_name: 'Facebook Page',
          author_name: pageName,
          author_profile_url: pageUrl,
          post_text: (pageName + ' — ' + txt.replace(/\\n+/g, ' ')).slice(0, 1400)
        });
      }
      return out;
    })()"""
    raw = await cdp.eval(js)
    out: list[dict[str, str]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("author_name"):
                item["author_name"] = _clean_operator_name(item.get("author_name") or "")
                if item["author_name"]:
                    out.append(normalize_scraped_post(item, default_group_name="Facebook Page"))
    return out


async def _extract_marketplace_candidates(cdp: CDPSession) -> list[dict[str, str]]:
    """Extract dump-truck rental item links from facebook.com/marketplace/search/?query=..."""
    js = """(function(){
      var links = Array.prototype.slice.call(document.querySelectorAll('a[href*="/marketplace/item/"]'));
      var out = [];
      var seen = {};
      for (var i = 0; i < links.length; i++) {
        var h = (links[i].href || '').split('?')[0];
        if (!h || seen[h]) continue;
        var txt = (links[i].innerText || '').trim().replace(/\\n+/g, ' ');
        if (txt.length < 8) continue;
        seen[h] = true;
        out.push({ url: h, card_text: txt.slice(0, 400) });
      }
      return out;
    })()"""
    raw = await cdp.eval(js)
    items: list[dict[str, str]] = []
    if isinstance(raw, list):
        for r in raw:
            if not isinstance(r, dict):
                continue
            url = str(r.get("url") or "").strip()
            txt = str(r.get("card_text") or "").strip()
            low = txt.lower()
            if not url or not dumptruck_safety.is_allowed_facebook_url(url):
                continue
            # Pre-filter Marketplace cards: keep rental dump-truck listings, reject wing vans / mini-dumps / sale-only
            if dumptruck_safety.is_wing_type_text(txt):
                continue
            if any(k in low for k in ("mini dump", "minidump", "6 wheeler", "6-wheeler", "4 wheeler", "elf")):
                continue
            if not any(k in low for k in ("rent", "rental", "arkila", "hire", "hauling", "per day", "per trip")):
                continue
            if any(k in low for k in ("dump", "howo", "shacman", "10w", "10 wheeler", "12 wheeler", "18cbm", "20cbm")):
                items.append({"url": url, "card_text": txt})
    return items


async def _extract_marketplace_item_detail(cdp: CDPSession, item_url: str, card_text: str) -> dict[str, str] | None:
    """Open one Marketplace rental listing and extract seller profile, name, and full description."""
    await cdp.navigate(item_url, wait_s=3.8)
    detail = await cdp.eval(
        """(function(){
          var body = (document.body && document.body.innerText) ? document.body.innerText : '';
          var sellerName = '';
          var sellerUrl = '';
          var links = Array.prototype.slice.call(document.querySelectorAll('a[href*="/marketplace/profile/"], a[href*="profile.php?id="]'));
          for (var i = 0; i < links.length; i++) {
            var h = links[i].href || '';
            var t = (links[i].innerText || '').trim().split('\\n')[0].trim();
            if (t.length >= 2 && t.length <= 80 && t.toLowerCase().indexOf('seller details') === -1) {
              sellerName = t;
              sellerUrl = h;
              break;
            }
          }
          return { seller_name: sellerName, seller_url: sellerUrl, body: body.slice(0, 2200) };
        })()"""
    )
    if not isinstance(detail, dict):
        return None
    body = str(detail.get("body") or "")
    seller = str(detail.get("seller_name") or "").strip()
    seller_url = str(detail.get("seller_url") or "").strip()
    if not seller and not seller_url:
        return None
    return normalize_scraped_post(
        {
            "post_url": item_url,
            "group_name": "Facebook Marketplace",
            "group_url": "https://www.facebook.com/marketplace/",
            "author_name": seller or "Facebook Marketplace Operator",
            "author_profile_url": seller_url,
            "post_text": f"{card_text}\n{body}".strip()[:1800],
        },
        default_group_name="Facebook Marketplace",
    )


def select_groups_for_scan(
    active_groups: list[dict[str, str]],
    state: dict[str, Any],
    max_groups: int,
) -> list[dict[str, str]]:
    """Yield-weighted group selection: proven groups scan first; repeated 0-hit groups cool down to every 4th cycle."""
    if not active_groups or max_groups <= 0:
        return []
    streaks = state.setdefault("group_zero_streaks", {})
    cycle_num = int(state.get("group_cycle_counter") or 0) + 1
    state["group_cycle_counter"] = cycle_num

    def _hits_of(g: dict[str, str]) -> int:
        raw = re.sub(r"[^0-9]", "", str(g.get("Matching_Posts_Found") or "0"))
        return int(raw) if raw else 0

    eligible: list[dict[str, str]] = []
    for g in active_groups:
        gid = g.get("Group_ID") or ""
        streak = int(streaks.get(gid) or 0)
        # Cooldown groups with >=4 consecutive zero-hit scans unless it's every 4th cycle or they have historical hits
        if streak >= 4 and _hits_of(g) == 0 and (cycle_num % 4 != 0):
            continue
        eligible.append(g)

    pool = eligible or active_groups
    # Prioritize proven high-yield groups first while rotating cleanly through the pool
    pool_sorted = sorted(pool, key=lambda g: (-_hits_of(g), int(streaks.get(g.get("Group_ID") or "") or 0)))
    start_idx = int(state.get("group_scan_index") or 0) % len(pool_sorted)
    picked = [pool_sorted[(start_idx + i) % len(pool_sorted)] for i in range(min(max_groups, len(pool_sorted)))]
    state["group_scan_index"] = (start_idx + len(picked)) % len(pool_sorted)
    return picked


async def _enable_recent_posts_filter(cdp: CDPSession) -> bool:
    """Click Facebook Search's 'Recent Posts' switch so results return fresh daily posts instead of stale Top Posts."""
    js = """(function(){
      var switches = Array.prototype.slice.call(document.querySelectorAll('input[type="checkbox"], div[role="switch"], input[role="switch"]'));
      for (var i = 0; i < switches.length; i++) {
        var el = switches[i];
        var label = ((el.getAttribute('aria-label') || '') + ' ' + ((el.closest('div') && el.closest('div').innerText) || '')).toLowerCase();
        if (label.indexOf('recent posts') !== -1) {
          var checked = el.checked || el.getAttribute('aria-checked') === 'true';
          if (!checked) { el.click(); return true; }
          return true;
        }
      }
      return false;
    })()"""
    try:
        toggled = bool(await cdp.eval(js))
        if toggled:
            await asyncio.sleep(2.5)
        return toggled
    except Exception:
        return False


async def _mine_comments_from_lf_posts(
    cdp: CDPSession,
    lf_posts: list[dict[str, str]],
    *,
    max_posts: int = 2,
) -> list[dict[str, str]]:
    """Open active 'LF / Looking For Dump Truck' posts and mine comments from fleet owners offering available units."""
    mined: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for lp in lf_posts:
        purl = str(lp.get("post_url") or "").strip()
        if not purl or purl in seen_urls or not dumptruck_safety.is_allowed_facebook_url(purl):
            continue
        seen_urls.add(purl)
        if len(seen_urls) > max_posts:
            break
        await cdp.navigate(purl, wait_s=4.0)
        # Click "View more comments" once if present
        try:
            await cdp.eval(
                """(function(){
                  var btns = Array.prototype.slice.call(document.querySelectorAll('div[role="button"], span[role="button"]'));
                  for (var i = 0; i < btns.length; i++) {
                    var t = (btns[i].innerText || '').trim().toLowerCase();
                    if (t.indexOf('view more comments') !== -1 || t.indexOf('more comments') !== -1) {
                      btns[i].click();
                      return true;
                    }
                  }
                  return false;
                })()"""
            )
            await asyncio.sleep(1.5)
        except Exception:
            pass
        raw_comments = await cdp.eval(
            """(function(){
              var nodes = Array.prototype.slice.call(document.querySelectorAll('div[role="article"][aria-label*="Comment by"], div[role="article"][aria-label*="Reply by"]'));
              var out = [];
              for (var i = 0; i < nodes.length && out.length < 25; i++) {
                var el = nodes[i];
                var txt = (el.innerText || '').trim().replace(/\\n+/g, ' ');
                if (txt.length < 14) continue;
                var author = '';
                var prof = '';
                var links = Array.prototype.slice.call(el.querySelectorAll('a[href]'));
                for (var j = 0; j < links.length; j++) {
                  var h = links[j].href || '';
                  var lt = (links[j].innerText || '').trim().split('\\n')[0].trim();
                  var bad = (h.indexOf('/photo') !== -1 || h.indexOf('/hashtag/') !== -1 || h.indexOf('/posts/') !== -1 || h.indexOf('/search/') !== -1);
                  if (!bad && h.indexOf('facebook.com/') !== -1 && lt.length >= 2 && lt.length <= 70) {
                    author = lt;
                    prof = h;
                    break;
                  }
                }
                if (author && prof) {
                  out.push({ author_name: author, author_profile_url: prof, comment_text: txt.slice(0, 900) });
                }
              }
              return out;
            })()"""
        )
        if not isinstance(raw_comments, list):
            continue
        for c in raw_comments:
            if not isinstance(c, dict):
                continue
            ctext = str(c.get("comment_text") or "").strip()
            low = ctext.lower()
            # Keep only comments that actually offer units/rental/availability (skip "up", "pm sent", "how much")
            if dumptruck_safety.is_wing_type_text(ctext):
                continue
            offer_cue = any(
                k in low
                for k in (
                    "available", "meron", "may unit", "units", "for rent", "rental",
                    "howo", "shacman", "10w", "10 wheeler", "12w", "18cbm", "18 cbm",
                    "20cbm", "20 cbm", "22cbm", "09", "+639", "per day", "per month", "per trip",
                )
            )
            if not offer_cue:
                continue
            mined.append(
                normalize_scraped_post(
                    {
                        "post_url": purl,
                        "group_name": (lp.get("group_name") or "FB Group") + " (LF Comment)",
                        "group_url": lp.get("group_url") or "",
                        "author_name": c.get("author_name") or "",
                        "author_profile_url": c.get("author_profile_url") or "",
                        "post_text": f"FOR RENT / AVAILABLE OWNER COMMENT on LF dump truck post: {ctext}",
                    },
                    default_group_name=lp.get("group_name") or "FB Group",
                    default_group_url=lp.get("group_url") or "",
                )
            )
    return mined


async def run_search(args: argparse.Namespace) -> tuple[list[dict[str, str]], str]:
    port = int(args.port)
    groups_csv = Path(getattr(args, "groups_csv", DEFAULT_GROUPS_CSV))
    leads_csv = Path(getattr(args, "csv", DEFAULT_LEADS_CSV))
    state_path = Path(getattr(args, "state_path", dumptruck_state.DEFAULT_STATE_FILE))
    lock_path = Path(getattr(args, "lock_path", dumptruck_lock.DEFAULT_LOCK_FILE))
    query = (getattr(args, "query", "") or "18 cbm dump truck for rent").strip()
    max_groups = int(getattr(args, "max_groups", 5))
    scrolls = int(getattr(args, "scrolls", 3))
    use_llm = not bool(getattr(args, "no_llm", False))
    backend = str(getattr(args, "backend", "qwen"))
    include_global = not bool(getattr(args, "groups_only", False))

    state = dumptruck_state.load_state(state_path)
    base_dir = _resolve_base_dir(args)
    paused, why = dumptruck_safety.is_automation_paused(base_dir, state)
    if paused and not getattr(args, "ignore_pause", False) and "PAUSE_AUTOMATION" not in why:
        print(f"[Search] Skipped (cooldown active: {why})")
        return [], why

    with dumptruck_lock.cdp_lock("search", lock_file=lock_path) as acquired:
        if not acquired:
            print("[Search] Skipped: Chrome :9227 lock held by another job.")
            return [], "locked"

        tab = ensure_chrome_online(port, profile_dir=resolve_profile_dir(getattr(args, "profile_dir", "")))
        groups = load_groups_csv(groups_csv)
        leads = load_leads_csv(leads_csv)
        added_leads: list[dict[str, str]] = []
        stop_reason = ""
        today = datetime.date.today().isoformat()

        async def _ingest_posts(raw_posts: list[dict[str, str]], group_row: dict[str, str] | None = None) -> int:
            hits = 0
            for post in raw_posts:
                qres = dumptruck_llm.qualify_post(post, backend=backend, use_llm=use_llm)
                if not qres.get("qualified"):
                    continue
                rx = dumptruck_llm.extract_quote_regex(post.get("post_text", ""))
                cand = {
                    "Operator_Name": post.get("author_name") or "Facebook Operator",
                    "Group_Name": post.get("group_name") or (group_row.get("Group_Name") if group_row else ""),
                    "Group_URL": post.get("group_url") or (group_row.get("Group_URL") if group_row else ""),
                    "Post_URL": post.get("post_url") or "",
                    "Author_Profile_URL": post.get("author_profile_url") or "",
                    "Messenger_Thread_ID": post.get("messenger_thread_id") or "",
                    "Truck_Capacity_CBM": qres.get("capacity_cbm") or rx.get("Truck_Capacity_CBM") or "",
                    "Truck_Type": qres.get("truck_type") or rx.get("Truck_Type") or "",
                    "Unit_Count": qres.get("unit_count") or rx.get("Unit_Count") or "",
                    "Location": qres.get("location") or "",
                    "Rate_PHP_Per_Month": rx.get("Rate_PHP_Per_Month") or "",
                    "Rate_PHP_Per_Day": rx.get("Rate_PHP_Per_Day") or "",
                    "Rate_PHP_Per_Trip": rx.get("Rate_PHP_Per_Trip") or "",
                    "Rate_PHP_Per_CBM": rx.get("Rate_PHP_Per_CBM") or "",
                    "Driver_Included": rx.get("Driver_Included") or "",
                    "Fuel_Included": rx.get("Fuel_Included") or "",
                    "Phone_Number": rx.get("Phone_Number") or "",
                    "Post_Snippet": (post.get("post_text") or "").replace("\n", " ")[:320],
                    "Notes": f"Qualified ({qres.get('confidence', 'med')}): {qres.get('reason', '')}",
                }
                if merge_lead(leads, cand):
                    added_leads.append(leads[-1])
                    hits += 1
                    save_leads_csv(leads_csv, leads)
            return hits

        async with CDPSession(tab["webSocketDebuggerUrl"]) as cdp:
            lf_candidates: list[dict[str, str]] = []
            # 1. Global Facebook post search (broad rotated PH Taglish/Brand/Regional queries + Recent Posts toggle)
            if include_global:
                queries_to_run = [query]
                if not getattr(args, "single_query", False):
                    q_start = int(state.get("global_extra_index") or 0) % len(DEFAULT_SEARCH_QUERIES)
                    for offset in range(len(DEFAULT_SEARCH_QUERIES)):
                        q_extra = DEFAULT_SEARCH_QUERIES[(q_start + offset) % len(DEFAULT_SEARCH_QUERIES)]
                        if q_extra.lower() != query.lower() and len(queries_to_run) < 3:
                            queries_to_run.append(q_extra)
                    state["global_extra_index"] = (q_start + 2) % len(DEFAULT_SEARCH_QUERIES)
                    dumptruck_state.save_state(state, state_path)
                use_recent = bool(int(state.get("recent_toggle_parity") or 0) % 2 == 0)
                state["recent_toggle_parity"] = int(state.get("recent_toggle_parity") or 0) + 1
                dumptruck_state.save_state(state, state_path)
                for q_cur in queries_to_run:
                    enc = urllib.parse.quote(q_cur)
                    g_url = f"https://www.facebook.com/search/posts/?q={enc}"
                    url = await cdp.navigate(g_url, wait_s=4.0)
                    url, txt = await cdp.page_url_and_text()
                    gate = _handle_fb_gate(state, url, page_text=txt, context=f"global-search:{q_cur}", state_path=state_path)
                    if gate:
                        return added_leads, gate
                    recent_on = await _enable_recent_posts_filter(cdp) if use_recent else False
                    raw_posts = await _scroll_and_extract_posts(cdp, scrolls=max(4, scrolls))
                    for rp in raw_posts:
                        if rp.get("post_url") and dumptruck_safety.is_looking_for_dumptruck_post(rp.get("post_text", ""), rp.get("group_name", "")):
                            lf_candidates.append(rp)
                    hits = await _ingest_posts(raw_posts)
                    # Auto-capture newly discovered dump-truck groups from matching posts
                    new_grp_cands = [
                        {"Group_URL": p["group_url"], "Group_Name": p["group_name"], "Source": "post-hit"}
                        for p in raw_posts
                        if p.get("group_url")
                    ]
                    if new_grp_cands:
                        groups, g_add = merge_groups(groups, new_grp_cands)
                        if g_add:
                            save_groups_csv(groups_csv, groups)
                    tag_recent = " [Recent]" if recent_on else ""
                    print(f"  [Global FB Search '{q_cur}'{tag_recent}] Scanned {len(raw_posts)} posts -> +{hits} new >=18 CBM leads.", flush=True)

            # 2. Scan individual active Public/Joined Facebook Groups (yield-weighted rotation + multi-keyword + chronological feed)
            active_groups = [
                g
                for g in groups
                if (g.get("Status") or "Active").lower() == "active"
                and not (
                    (g.get("Privacy") or "").lower() == "private"
                    and "unjoined private" in (g.get("Notes") or "").lower()
                )
            ]
            if active_groups and max_groups > 0:
                to_scan = select_groups_for_scan(active_groups, state, max_groups)
                term_idx = int(state.get("in_group_term_index") or 0) % len(IN_GROUP_SEARCH_TERMS)
                rotated_term = IN_GROUP_SEARCH_TERMS[term_idx]
                if int(state.get("group_scan_index") or 0) < len(to_scan):
                    state["in_group_term_index"] = (term_idx + 1) % len(IN_GROUP_SEARCH_TERMS)
                dumptruck_state.save_state(state, state_path)

                for grp in to_scan:
                    gid = grp["Group_ID"]
                    gname_low = (grp.get("Group_Name") or "").lower()
                    in_group_term = rotated_term if ("dump" in gname_low or "10w" in gname_low or "10 &" in gname_low) else "dump truck for rent"
                    grp_q = urllib.parse.quote(in_group_term)
                    grp_search_url = f"https://www.facebook.com/groups/{gid}/search/?q={grp_q}"
                    url = await cdp.navigate(grp_search_url, wait_s=4.5)
                    url, txt = await cdp.page_url_and_text()
                    gate = _handle_fb_gate(state, url, page_text=txt, context=f"group:{gid}", state_path=state_path)
                    if gate:
                        stop_reason = gate
                        break
                    low_txt = txt.lower()
                    if "this group is private" in low_txt or ("private group" in low_txt and "join group" in low_txt):
                        grp["Privacy"] = "Private"
                        grp["Notes"] = "Unjoined private group — join manually in Chrome :9227 to scan"
                        grp["Last_Scanned"] = today
                        save_groups_csv(groups_csv, groups)
                        print(f"  [Group '{grp.get('Group_Name', gid)[:40]}'] Private (not joined yet) — skipped.", flush=True)
                        continue
                    if "public group" in low_txt:
                        grp["Privacy"] = "Public"
                    raw_posts = await _scroll_and_extract_posts(
                        cdp,
                        scrolls=max(3, scrolls),
                        default_group_name=grp.get("Group_Name", gid),
                        default_group_url=grp.get("Group_URL", ""),
                    )
                    # Fallback to chronological New Posts feed if in-group search returned <2 posts
                    if len(raw_posts) < 2:
                        grp_feed_url = f"https://www.facebook.com/groups/{gid}/?sorting_setting=CHRONOLOGICAL"
                        url = await cdp.navigate(grp_feed_url, wait_s=4.0)
                        url, txt = await cdp.page_url_and_text()
                        gate = _handle_fb_gate(state, url, page_text=txt, context=f"group-feed:{gid}", state_path=state_path)
                        if gate:
                            stop_reason = gate
                            break
                        if "this group is private" in txt.lower() or ("private group" in txt.lower() and "join group" in txt.lower()):
                            grp["Privacy"] = "Private"
                            grp["Notes"] = "Unjoined private group — join manually in Chrome :9227 to scan"
                            grp["Last_Scanned"] = today
                            save_groups_csv(groups_csv, groups)
                            print(f"  [Group '{grp.get('Group_Name', gid)[:40]}'] Private (not joined yet) — skipped.", flush=True)
                            continue
                        feed_posts = await _scroll_and_extract_posts(
                            cdp,
                            scrolls=max(2, scrolls - 1),
                            default_group_name=grp.get("Group_Name", gid),
                            default_group_url=grp.get("Group_URL", ""),
                        )
                        raw_posts.extend(feed_posts)
                    for rp in raw_posts:
                        if rp.get("post_url") and dumptruck_safety.is_looking_for_dumptruck_post(rp.get("post_text", ""), rp.get("group_name", "")):
                            lf_candidates.append(rp)
                    hits = await _ingest_posts(raw_posts, group_row=grp)
                    streaks = state.setdefault("group_zero_streaks", {})
                    streaks[gid] = 0 if hits > 0 else int(streaks.get(gid) or 0) + 1
                    dumptruck_state.save_state(state, state_path)
                    grp["Last_Scanned"] = today
                    prev_hits = int(re.sub(r"[^0-9]", "", grp.get("Matching_Posts_Found") or "0") or 0)
                    grp["Matching_Posts_Found"] = str(prev_hits + hits)
                    save_groups_csv(groups_csv, groups)
                    print(f"  [Group '{grp.get('Group_Name', gid)[:40]}' ({in_group_term})] Scanned {len(raw_posts)} posts -> +{hits} new >=18 CBM leads.", flush=True)
                    await asyncio.sleep(random.uniform(2.0, 4.0))

            # 2b. Mine comments from active "LF / Looking For Dump Truck" posts (direct fleet owners reply there!)
            if lf_candidates and not stop_reason:
                mined_comments = await _mine_comments_from_lf_posts(cdp, lf_candidates, max_posts=2)
                c_hits = await _ingest_posts(mined_comments)
                print(f"  [LF Comment-Miner] Mined {len(mined_comments)} owner comments from {min(2, len(lf_candidates))} LF posts -> +{c_hits} new >=18 CBM leads.", flush=True)

            # 3. Facebook Business Pages Search (commercial fleets with public Message buttons!)
            include_pages = bool(getattr(args, "include_pages", include_global)) and not bool(getattr(args, "no_pages", False))
            if include_pages and not stop_reason:
                pg_idx = int(state.get("page_query_index") or 0) % len(PAGE_SEARCH_QUERIES)
                pg_q = PAGE_SEARCH_QUERIES[pg_idx]
                state["page_query_index"] = (pg_idx + 1) % len(PAGE_SEARCH_QUERIES)
                dumptruck_state.save_state(state, state_path)
                pg_url = f"https://www.facebook.com/search/pages/?q={urllib.parse.quote(pg_q)}"
                url = await cdp.navigate(pg_url, wait_s=4.0)
                url, txt = await cdp.page_url_and_text()
                gate = _handle_fb_gate(state, url, page_text=txt, context=f"pages-search:{pg_q}", state_path=state_path)
                if gate:
                    stop_reason = gate
                else:
                    await cdp.scroll_feed(steps=max(2, scrolls - 1), pause_s=1.8)
                    page_posts = await _extract_pages_from_search(cdp)
                    p_hits = await _ingest_posts(page_posts)
                    print(f"  [FB Pages '{pg_q}'] Scanned {len(page_posts)} pages -> +{p_hits} new >=18 CBM leads.", flush=True)

            # 4. Facebook Marketplace Rental Search (dump trucks for rent, skips sale-only/wing-van)
            include_mkt = bool(getattr(args, "include_marketplace", include_global)) and not bool(getattr(args, "no_marketplace", False))
            if include_mkt and not stop_reason:
                mk_idx = int(state.get("marketplace_query_index") or 0) % len(MARKETPLACE_SEARCH_QUERIES)
                mk_q = MARKETPLACE_SEARCH_QUERIES[mk_idx]
                state["marketplace_query_index"] = (mk_idx + 1) % len(MARKETPLACE_SEARCH_QUERIES)
                dumptruck_state.save_state(state, state_path)
                mk_url = f"https://www.facebook.com/marketplace/search/?query={urllib.parse.quote(mk_q)}"
                url = await cdp.navigate(mk_url, wait_s=4.5)
                url, txt = await cdp.page_url_and_text()
                gate = _handle_fb_gate(state, url, page_text=txt, context=f"marketplace:{mk_q}", state_path=state_path)
                if gate:
                    stop_reason = gate
                else:
                    await cdp.scroll_feed(steps=2, pause_s=1.8)
                    cands = await _extract_marketplace_candidates(cdp)
                    mk_posts: list[dict[str, str]] = []
                    for item in cands[:4]:
                        det = await _extract_marketplace_item_detail(cdp, item["url"], item["card_text"])
                        if det:
                            mk_posts.append(det)
                        await asyncio.sleep(random.uniform(1.2, 2.5))
                    m_hits = await _ingest_posts(mk_posts)
                    print(f"  [FB Marketplace '{mk_q}'] Checked {len(mk_posts)}/{len(cands)} rental items -> +{m_hits} new >=18 CBM leads.", flush=True)

        if added_leads:
            dumptruck_hub_client.push_leads(added_leads, base_dir=base_dir)
        if groups:
            dumptruck_hub_client.push_groups(groups, base_dir=base_dir)
        print(f"[Search] Finished: +{len(added_leads)} new 18 CBM dump truck leads (total {len(leads)} in {leads_csv.name})")
        return added_leads, stop_reason


async def _post_comment_on_current_page(cdp: CDPSession, comment_text: str, *, send: bool) -> tuple[bool, str]:
    """Focus the Facebook post comment box, clear leftover text, insert text, and optionally submit."""
    focus_js = """(function(){
      var boxes = Array.prototype.slice.call(document.querySelectorAll('div[role="textbox"][contenteditable="true"]'));
      for (var i = 0; i < boxes.length; i++) {
        var label = ((boxes[i].getAttribute('aria-label') || '') + ' ' + (boxes[i].innerText || '')).toLowerCase();
        if (label.indexOf('comment') !== -1 || label.indexOf('write a public comment') !== -1 || label.indexOf('write an answer') !== -1) {
          boxes[i].scrollIntoView({block: 'center'});
          var r = boxes[i].getBoundingClientRect();
          if (r.width > 40 && r.height > 10) {
            boxes[i].focus();
            return { ok: true, x: r.left + r.width / 2, y: r.top + r.height / 2 };
          }
        }
      }
      return { ok: false };
    })()"""
    res = await cdp.eval(focus_js)
    if not isinstance(res, dict) or not res.get("ok"):
        return False, "comment_box_not_found"
    await cdp.click_point(res["x"], res["y"])
    await asyncio.sleep(0.4)
    await cdp.clear_focused_input()
    await cdp.insert_text_and_enter(comment_text, submit=send)
    await asyncio.sleep(2.0 if send else 0.5)
    return True, "sent" if send else "dry_run_filled"


def _recipient_header_matches(header_text: str, expected_recipient: str) -> bool:
    """Strict recipient-name verification on the Messenger chat header before typing a single character."""
    exp = _clean_operator_name(expected_recipient).lower()
    if not exp or exp in ("facebook operator", "anonymous participant", "group member"):
        return True
    hdr = re.sub(r"\s+", " ", (header_text or "").lower()).strip()
    if not hdr:
        return False
    # Exact substring match (e.g. "ando dee p. ramos" inside "ando dee p. ramos active now")
    if exp in hdr:
        return True
    # Token-level match ignoring single-letter middle initials (e.g. "p.")
    exp_toks = [t for t in re.findall(r"[a-z0-9]+", exp) if len(t) >= 2]
    hdr_toks = set(re.findall(r"[a-z0-9]+", hdr))
    if not exp_toks:
        return False
    if len(exp_toks) == 1:
        return exp_toks[0] in hdr_toks
    matched = sum(1 for t in exp_toks if t in hdr_toks)
    # Require >= 2 matching tokens AND at least 67% of expected name tokens present in header
    return matched >= 2 and (matched / len(exp_toks)) >= 0.67


async def _close_all_chat_docks(cdp: CDPSession) -> int:
    """Close ALL floating Facebook Messenger chat popup docks so a previous person's chat can NEVER receive the next DM."""
    close_js = """(function(){
      var clicked = 0;
      var sels = [
        '[aria-label="Close chat"]',
        '[aria-label="Close tab"]',
        '[aria-label*="Close chat" i]',
        'div[role="dialog"] [aria-label="Close"]'
      ];
      var btns = Array.prototype.slice.call(document.querySelectorAll(sels.join(',')));
      for (var i = 0; i < btns.length; i++) {
        var r = btns[i].getBoundingClientRect();
        if (r.width > 8 && r.height > 8) {
          btns[i].click();
          clicked++;
        }
      }
      return clicked;
    })()"""
    total = 0
    for _ in range(3):
        n = int(await cdp.eval(close_js) or 0)
        total += n
        if n == 0:
            break
        await asyncio.sleep(0.45)
    return total


async def _locate_messenger_composer(cdp: CDPSession, expected_recipient: str = "") -> dict[str, Any]:
    """Locate a visible Messenger composer textbox AND strictly verify its chat header matches `expected_recipient`."""
    inspect_js = """(function(){
      var boxes = Array.prototype.slice.call(document.querySelectorAll('div[role="textbox"][contenteditable="true"], div[data-lexical-editor="true"][contenteditable="true"]'));
      var cands = [];
      for (var i = boxes.length - 1; i >= 0; i--) {
        var box = boxes[i];
        var al = (box.getAttribute('aria-label') || '').toLowerCase();
        var ph = (box.getAttribute('aria-placeholder') || '').toLowerCase();
        if (al.indexOf('message') === -1 && ph.indexOf('message') === -1 && al !== 'aa') continue;
        var br = box.getBoundingClientRect();
        if (br.width < 40 || br.height < 10) continue;

        // Walk up to the enclosing chat popup dock or main Messenger thread container
        var container = box.closest('[role="dialog"], [aria-label*="Conversation with" i], [role="main"]') || document.body;
        var cr = container.getBoundingClientRect();
        var parts = [];
        var cLabel = container.getAttribute('aria-label') || '';
        if (cLabel) parts.push(cLabel);
        // Inspect ONLY header elements in the top 130px of the chat container (NEVER message bubbles!)
        var headerNodes = Array.prototype.slice.call(container.querySelectorAll('h1, h2, h3, h4, a[href], span[dir="auto"]'));
        for (var h = 0; h < headerNodes.length; h++) {
          var nr = headerNodes[h].getBoundingClientRect();
          if (nr.width < 10 || nr.height < 8) continue;
          if ((nr.top - cr.top) <= 135 && nr.bottom < (br.top - 20)) {
            var nt = (headerNodes[h].innerText || '').trim();
            if (nt && nt.length >= 2 && nt.length <= 120) parts.push(nt);
          }
        }
        cands.push({
          x: br.left + br.width / 2,
          y: br.top + br.height / 2,
          header: parts.join(' | ').slice(0, 400),
          is_dialog: container.getAttribute('role') === 'dialog'
        });
      }
      return cands;
    })()"""
    cands = await cdp.eval(inspect_js)
    if not isinstance(cands, list) or not cands:
        return {"ok": False}

    clean_exp = _clean_operator_name(expected_recipient)
    if not clean_exp or clean_exp.lower() in ("facebook operator", "anonymous participant", "group member"):
        first = cands[0]
        return {"ok": True, "x": first["x"], "y": first["y"], "header": first.get("header", "")}

    for cand in cands:
        hdr = str(cand.get("header") or "")
        if _recipient_header_matches(hdr, clean_exp):
            return {"ok": True, "x": cand["x"], "y": cand["y"], "header": hdr}

    # HARD SAFETY ABORT: Composer(s) exist on page, but NONE of their chat headers match expected_recipient!
    headers_seen = [str(c.get("header") or "")[:80] for c in cands]
    print(f"  [Safety Lock] Blocked wrong-recipient composer! Expected='{clean_exp}', open headers={headers_seen}", flush=True)
    return {"ok": False, "mismatch": True, "headers_seen": headers_seen}


async def _send_messenger_dm_from_profile_or_thread(
    cdp: CDPSession,
    profile_url: str,
    thread_id: str,
    dm_text: str,
    *,
    send: bool,
    state: dict[str, Any] | None = None,
    state_path: Path = dumptruck_state.DEFAULT_STATE_FILE,
    context: str = "dm",
    operator_name: str = "",
) -> tuple[bool, str, str]:
    """Open Facebook Messenger chat strictly via facebook.com (never messenger.com), verify recipient header, fill & send.

    3-tier fallback (every tier enforces strict recipient-header verification before typing!):
      1. Existing `thread_id` -> `facebook.com/messages/t/<thread_id>`
      2. `profile_url` -> close ALL old chat docks first, click profile `Message` button, verify dock header == operator
      3. `facebook.com/messages/new/` -> exact-name recipient match under `Send message to` + verify header == operator
    """
    dm_box: dict[str, Any] = {"ok": False}
    clean_op = _clean_operator_name(operator_name)
    used_profile_dock = False

    if thread_id:
        target_url = f"https://www.facebook.com/messages/t/{thread_id}"
        await cdp.navigate(target_url, wait_s=4.0)
        if state is not None:
            u, t = await cdp.page_url_and_text()
            gate = _handle_fb_gate(state, u, page_text=t, context=context, state_path=state_path)
            if gate:
                return False, f"gate:{gate}", thread_id
        await _dismiss_fb_scam_modal(cdp)
        dm_box = await _locate_messenger_composer(cdp, expected_recipient=clean_op)

    if not dm_box.get("ok") and profile_url and dumptruck_safety.is_allowed_facebook_url(profile_url):
        await cdp.navigate(profile_url, wait_s=4.5)
        if state is not None:
            u, t = await cdp.page_url_and_text()
            gate = _handle_fb_gate(state, u, page_text=t, context=context, state_path=state_path)
            if gate:
                return False, f"gate:{gate}", thread_id
        # CRITICAL: Close ALL leftover floating Messenger chat docks from previous leads BEFORE clicking Message!
        await _close_all_chat_docks(cdp)
        click_msg_js = """(function(){
          var btns = Array.prototype.slice.call(document.querySelectorAll('div[role="button"], a[role="button"]'));
          for (var i = 0; i < btns.length; i++) {
            if (btns[i].closest('div[role="dialog"]')) continue;
            var t = (btns[i].innerText || '').trim().toLowerCase();
            var al = (btns[i].getAttribute('aria-label') || '').trim().toLowerCase();
            if (t === 'message' || al === 'message' || t === 'send message' || al === 'send message') {
              var r = btns[i].getBoundingClientRect();
              if (r.width > 20 && r.height > 10 && r.top > 80 && r.top < 750) {
                return { ok: true, x: r.left + r.width / 2, y: r.top + r.height / 2 };
              }
            }
          }
          return { ok: false };
        })()"""
        btn = await cdp.eval(click_msg_js)
        if isinstance(btn, dict) and btn.get("ok"):
            await cdp.click_point(btn["x"], btn["y"])
            await asyncio.sleep(3.5)
            if state is not None:
                u, t = await cdp.page_url_and_text()
                gate = _handle_fb_gate(state, u, page_text=t, context=context, state_path=state_path)
                if gate:
                    return False, f"gate:{gate}", thread_id
            await _dismiss_fb_scam_modal(cdp)
            dm_box = await _locate_messenger_composer(cdp, expected_recipient=clean_op)
            if dm_box.get("ok"):
                used_profile_dock = True

    if not dm_box.get("ok") and clean_op and len(clean_op) >= 4 and clean_op.lower() != "facebook operator":
        await cdp.navigate("https://www.facebook.com/messages/new/", wait_s=4.5)
        if state is not None:
            u, t = await cdp.page_url_and_text()
            gate = _handle_fb_gate(state, u, page_text=t, context=context, state_path=state_path)
            if gate:
                return False, f"gate:{gate}", thread_id
        pos: Any = None
        for _ in range(5):
            pos = await cdp.eval(
                """(function(){
                  var inp = document.querySelector('input[aria-label="Send message to"]');
                  if (!inp) return { ok: false };
                  inp.focus();
                  var r = inp.getBoundingClientRect();
                  return { ok: true, x: r.left + r.width / 2, y: r.top + r.height / 2 };
                })()"""
            )
            if isinstance(pos, dict) and pos.get("ok"):
                break
            await asyncio.sleep(1.0)
        if isinstance(pos, dict) and pos.get("ok"):
            await cdp.click_point(pos["x"], pos["y"])
            await asyncio.sleep(0.3)
            await cdp.send("Input.insertText", {"text": clean_op})
            await asyncio.sleep(3.0)
            target_json = json.dumps(clean_op.lower())
            pick_js = (
                "(function(){"
                f"var target = {target_json};"
                "var opts = Array.prototype.slice.call(document.querySelectorAll('div[role=\"option\"], li[role=\"option\"]'));"
                "for (var i = 0; i < opts.length; i++) {"
                "  var t = (opts[i].innerText || '').trim();"
                "  var firstLine = t.split('\\n')[0].trim().toLowerCase();"
                "  var r = opts[i].getBoundingClientRect();"
                "  if (r.width > 40 && r.height > 15 && r.height < 120 && firstLine === target) {"
                "    var inner = opts[i].querySelector('a, div[role=\"button\"], span') || opts[i];"
                "    opts[i].dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));"
                "    inner.click();"
                "    opts[i].click();"
                "    return { ok: true, txt: firstLine };"
                "  }"
                "}"
                "return { ok: false };"
                "})()"
            )
            picked = await cdp.eval(pick_js)
            if isinstance(picked, dict) and picked.get("ok"):
                await asyncio.sleep(3.0)
                await _dismiss_fb_scam_modal(cdp)
                dm_box = await _locate_messenger_composer(cdp, expected_recipient=clean_op)

    if not dm_box.get("ok"):
        err_reason = "recipient_mismatch" if dm_box.get("mismatch") else "message_button_not_found"
        return False, err_reason, thread_id

    await cdp.click_point(dm_box["x"], dm_box["y"])
    await asyncio.sleep(0.4)
    await cdp.clear_focused_input()
    await cdp.insert_text_and_enter(dm_text, submit=send)

    # Poll window.location.href up to 6s on live send, then inspect open chat dock link, then numeric profile_id fallback
    captured_tid = thread_id
    if send:
        for _ in range(12):
            await asyncio.sleep(0.5)
            cur_url = str(await cdp.eval("window.location.href") or "")
            found_tid = dumptruck_safety.extract_messenger_thread_id(cur_url)
            if found_tid:
                captured_tid = found_tid
                break
        if not captured_tid:
            # Inspect ONLY open Messenger chat popup dock (role="dialog"), never the left sidebar
            dock_href = await cdp.eval(
                """(function(){
                  var dialogs = Array.prototype.slice.call(document.querySelectorAll('div[role="dialog"]'));
                  for (var i = dialogs.length - 1; i >= 0; i--) {
                    var a = dialogs[i].querySelector('a[href*="/messages/t/"], a[href*="/messages/e2ee/t/"]');
                    if (a && a.href) return a.href;
                  }
                  return '';
                })()"""
            )
            captured_tid = dumptruck_safety.extract_messenger_thread_id(str(dock_href or ""))
        if not captured_tid and profile_url:
            captured_tid = _extract_numeric_profile_id(profile_url)
    else:
        await asyncio.sleep(0.5)
        cur_url = str(await cdp.eval("window.location.href") or "")
        captured_tid = dumptruck_safety.extract_messenger_thread_id(cur_url) or thread_id

    if used_profile_dock:
        await _close_all_chat_docks(cdp)
    return True, ("sent" if send else "dry_run_filled"), captured_tid


async def run_engage(args: argparse.Namespace) -> dict[str, Any]:
    port = int(args.port)
    leads_csv = Path(getattr(args, "csv", DEFAULT_LEADS_CSV))
    state_path = Path(getattr(args, "state_path", dumptruck_state.DEFAULT_STATE_FILE))
    lock_path = Path(getattr(args, "lock_path", dumptruck_lock.DEFAULT_LOCK_FILE))
    base_dir = _resolve_base_dir(args)
    mode = str(getattr(args, "mode", "both")).lower().strip()
    limit = int(getattr(args, "limit", 2))
    daily_cap = int(getattr(args, "daily_cap", 5))
    delay = float(getattr(args, "delay", 45.0))
    send = bool(getattr(args, "send", False))
    yes = bool(getattr(args, "yes", False))
    preview_only = bool(getattr(args, "preview_only", False))
    operator_filter = (getattr(args, "operator", "") or "").strip().lower()
    use_llm = not bool(getattr(args, "no_llm", False))
    backend = str(getattr(args, "backend", "qwen"))

    state = dumptruck_state.load_state(state_path)
    today = datetime.date.today().isoformat()
    account_label = _active_account_label(getattr(args, "profile_dir", ""))
    result = {"previewed": 0, "sent": 0, "skipped": 0, "stop": ""}

    if not preview_only:
        prot_cd, prot_why = dumptruck_state.is_protected_cooldown_active(state)
        if prot_cd and not getattr(args, "ignore_pause", False):
            print(f"[Engage] Blocked (protected cooldown: {prot_why})")
            result["stop"] = f"cooldown active: {prot_why}"
            return result

    if send:
        paused, why = dumptruck_safety.is_automation_paused(base_dir, state)
        if paused and not getattr(args, "ignore_pause", False):
            print(f"[Engage] Blocked (paused: {why})")
            result["stop"] = why
            return result
        if not yes:
            confirm = input("Type SEND to post live Facebook comments/DMs: ").strip()
            if confirm != "SEND":
                print("[Engage] Aborted (confirmation not received).")
                return result

    leads = load_leads_csv(leads_csv)

    def _lead_has_unclaimed_channel(r: dict[str, str]) -> bool:
        if not send:
            return True
        pk = _make_post_key(r)
        need_c = mode in ("both", "comment") and bool(r.get("Post_URL"))
        need_d = mode in ("both", "dm")
        c_open = need_c and not dumptruck_state.is_post_claimed(state, pk, "comment")
        d_open = need_d and not dumptruck_state.is_post_claimed(state, pk, "dm")
        return c_open or d_open

    candidates = [
        r
        for r in leads
        if (r.get("Outreach_Status") or "Pending") == "Pending"
        and (not operator_filter or operator_filter in (r.get("Operator_Name") or "").lower())
        and _lead_has_unclaimed_channel(r)
    ][:limit]

    if not candidates:
        print("[Engage] No Pending 18 CBM dump truck leads to contact.")
        return result

    if preview_only and not send:
        v_idx = int(state.get("variant_index") or 0)
        for row in candidates:
            draft = dumptruck_llm.draft_initial_outreach(
                row,
                mode=mode,
                variant_index=v_idx,
                use_llm=use_llm,
                backend=backend,
                instructions_path=base_dir / "docs" / "Qwen Outreach Instructions.md",
                recent_comments=state.get("recent_comments") or [],
                recent_dms=state.get("recent_dms") or [],
            )
            v_idx += 1
            print(f"\n--- PREVIEW: {row.get('Operator_Name')} ({row.get('Group_Name')}) ---")
            if draft["comment"]:
                print(f"[Comment]: {draft['comment']}")
            if draft["dm"]:
                print(f"[Messenger DM]: {draft['dm']}")
            result["previewed"] += 1
        return result

    with dumptruck_lock.cdp_lock("engage", lock_file=lock_path) as acquired:
        if not acquired:
            print("[Engage] Skipped: Chrome :9227 lock held by another job.")
            result["stop"] = "locked"
            return result

        tab = ensure_chrome_online(port, profile_dir=resolve_profile_dir(getattr(args, "profile_dir", "")))
        async with CDPSession(tab["webSocketDebuggerUrl"]) as cdp:
            for idx, row in enumerate(candidates):
                if send and not getattr(args, "ignore_pause", False):
                    paused_now, pause_why = dumptruck_safety.is_automation_paused(base_dir, state)
                    if paused_now:
                        print(f"[Engage] Stopped mid-batch (paused: {pause_why}).")
                        result["stop"] = pause_why
                        break
                if send and daily_cap > 0 and dumptruck_state.daily_engage_count(state, today) >= daily_cap:
                    print(f"[Engage] Reached daily cold-DM cap ({daily_cap}/day). Stopping cleanly.")
                    result["stop"] = "daily_cap"
                    break

                v_idx = int(state.get("variant_index") or 0)
                state["variant_index"] = v_idx + 1
                draft = dumptruck_llm.draft_initial_outreach(
                    row,
                    mode=mode,
                    variant_index=v_idx,
                    use_llm=use_llm,
                    backend=backend,
                    instructions_path=base_dir / "docs" / "Qwen Outreach Instructions.md",
                    recent_comments=state.get("recent_comments") or [],
                    recent_dms=state.get("recent_dms") or [],
                )
                post_url = row.get("Post_URL") or ""
                post_key = _make_post_key(row)
                op_name = row.get("Operator_Name") or ""

                if send:
                    allowed, claim_why = dumptruck_hub_client.claim_lead(row, base_dir=base_dir)
                    if not allowed:
                        print(f"  [Hub Dedupe] Skipping {op_name}: already claimed ({claim_why})")
                        row["Outreach_Status"] = "Contacted"
                        save_leads_csv(leads_csv, leads)
                        result["skipped"] += 1
                        continue

                comment_ok = False
                dm_ok = False
                comment_err = ""
                dm_err = ""
                gate_hit = ""

                # Step 1: Comment under group post
                if mode in ("both", "comment") and post_url and draft["comment"]:
                    if send and dumptruck_state.is_post_claimed(state, post_key, "comment"):
                        print(f"  [Skip Comment] Already claimed {post_key}")
                    else:
                        url = await cdp.navigate(post_url, wait_s=4.0)
                        url, txt = await cdp.page_url_and_text()
                        gate = _handle_fb_gate(state, url, page_text=txt, context=f"comment:{row.get('Operator_Name')}", state_path=state_path)
                        if gate:
                            result["stop"] = gate
                            break
                        if send:
                            dumptruck_state.claim_post_engagement(state, post_key, "comment")
                            dumptruck_state.save_state(state, state_path)
                        ok_c, status_c = await _post_comment_on_current_page(cdp, draft["comment"], send=send)
                        comment_ok = ok_c
                        if not ok_c:
                            comment_err = status_c
                            await record_debug_snapshot(
                                cdp,
                                base_dir=base_dir,
                                tag="comment_fail",
                                operator=op_name,
                                reason=status_c,
                                extra={"post_url": post_url},
                            )
                        print(f"  [Comment -> {row.get('Operator_Name')}] {status_c}", flush=True)
                        if send and ok_c:
                            row["Comment_Status"] = "Sent"
                            row["Outreach_Status"] = "Contacted"
                            row["Date_Contacted"] = today
                            row["Notes"] = _tag_notes_with_account(row.get("Notes") or "", account_label)
                            dumptruck_state.record_recent_outreach(state, "comment", draft["comment"])
                            save_leads_csv(leads_csv, leads)

                # Step 2: Messenger DM
                if mode in ("both", "dm") and draft["dm"]:
                    if send and dumptruck_state.is_post_claimed(state, post_key, "dm"):
                        print(f"  [Skip DM] Already claimed {post_key}")
                    else:
                        if send:
                            dumptruck_state.claim_post_engagement(state, post_key, "dm")
                            dumptruck_state.save_state(state, state_path)
                        ok_d, status_d, captured_tid = await _send_messenger_dm_from_profile_or_thread(
                            cdp,
                            row.get("Author_Profile_URL") or "",
                            row.get("Messenger_Thread_ID") or "",
                            draft["dm"],
                            send=send,
                            state=state,
                            state_path=state_path,
                            context=f"dm:{row.get('Operator_Name')}",
                            operator_name=row.get("Operator_Name") or "",
                        )
                        if status_d.startswith("gate:"):
                            gate_hit = status_d.split(":", 1)[1]
                        else:
                            url, txt = await cdp.page_url_and_text()
                            gate_hit = _handle_fb_gate(state, url, page_text=txt, context=f"dm:{row.get('Operator_Name')}", state_path=state_path)
                        dm_ok = ok_d and not gate_hit
                        if gate_hit:
                            await record_debug_snapshot(
                                cdp,
                                base_dir=base_dir,
                                tag=f"gate_{gate_hit}",
                                operator=op_name,
                                reason=status_d,
                            )
                        elif not dm_ok:
                            dm_err = status_d
                            await record_debug_snapshot(
                                cdp,
                                base_dir=base_dir,
                                tag=status_d or "dm_fail",
                                operator=op_name,
                                reason=status_d,
                                extra={"profile_url": row.get("Author_Profile_URL") or ""},
                            )
                        if captured_tid:
                            row["Messenger_Thread_ID"] = captured_tid
                            state.setdefault("thread_to_lead", {})[captured_tid] = row.get("Operator_Name", "")
                        print(f"  [Messenger DM -> {row.get('Operator_Name')}] {status_d} (tid={captured_tid or 'pending'})", flush=True)
                        if send and dm_ok:
                            row["DM_Status"] = "Sent"
                            row["Outreach_Status"] = "Contacted"
                            row["Date_Contacted"] = today
                            row["Notes"] = _tag_notes_with_account(row.get("Notes") or "", account_label)
                            dumptruck_state.record_recent_outreach(state, "dm", draft["dm"])
                            save_leads_csv(leads_csv, leads)
                        elif send and status_d == "message_button_not_found":
                            row["DM_Status"] = "Restricted"
                            save_leads_csv(leads_csv, leads)

                if send:
                    if comment_ok or dm_ok:
                        dumptruck_state.record_engage_sent(state, today)
                        save_leads_csv(leads_csv, leads)
                        dumptruck_state.save_state(state, state_path)
                        dumptruck_hub_client.push_leads([row], base_dir=base_dir)
                        dumptruck_hub_client.report_event(
                            level="info",
                            step="engage",
                            error_code="",
                            operator_name=op_name,
                            message=f"Outreach sent (comment={row.get('Comment_Status')}, dm={row.get('DM_Status')})",
                            detail=row.get("Messenger_Thread_ID") or row.get("Post_URL") or "",
                            base_dir=base_dir,
                        )
                        result["sent"] += 1
                    elif not gate_hit:
                        row["Outreach_Status"] = "Failed"
                        save_leads_csv(leads_csv, leads)
                        dumptruck_state.save_state(state, state_path)
                        err_code = dm_err or comment_err or "outreach_failed"
                        dumptruck_hub_client.push_leads([row], base_dir=base_dir)
                        dumptruck_hub_client.report_event(
                            level="error",
                            step="engage",
                            error_code=err_code,
                            operator_name=op_name,
                            message=f"Outreach failed for {op_name}: comment={comment_err or 'n/a'}, dm={dm_err or 'n/a'}",
                            detail=row.get("Author_Profile_URL") or row.get("Post_URL") or "",
                            base_dir=base_dir,
                        )
                        result["skipped"] += 1
                    if gate_hit:
                        result["stop"] = gate_hit
                        break
                    if (comment_ok or dm_ok) and idx < len(candidates) - 1 and delay > 0:
                        jitter = delay * random.uniform(0.85, 1.3)
                        print(f"  [Throttle] Sleeping {jitter:.1f}s before next operator...", flush=True)
                        await asyncio.sleep(jitter)
                else:
                    if gate_hit:
                        result["stop"] = gate_hit
                        break
                    result["previewed"] += 1

    return result


_META_UI_TEXTS = {
    "delivered",
    "sent",
    "seen",
    "active now",
    "you sent",
    "reply",
    "react",
    "more",
    "unsent a message",
}


def evaluate_inbox_thread(
    *,
    lead: dict[str, str],
    thread_id: str,
    messages: list[dict[str, str]],
    attachments: list[dict[str, Any]],
    state: dict[str, Any],
    today: str,
    backend: str = "qwen",
    use_llm: bool = True,
    max_daily_replies: int = 3,
) -> dict[str, Any]:
    """Pure, sender-aware inbox thread evaluator.

    - Ignores 'meta' UI chrome ('Delivered', 'Seen', timestamps).
    - NEVER extracts quote fields from our own ('me') messages.
    - NEVER triggers an auto-reply if the latest real message bubble is ours ('me').
    - Hashes ONLY the latest incoming ('them') bubble so our own reply never re-triggers.
    """
    real_msgs: list[dict[str, str]] = []
    for m in messages or []:
        sender = str(m.get("sender") or "meta").lower().strip()
        text = str(m.get("text") or "").strip()
        if sender not in ("me", "them") or not text:
            continue
        if text.lower() in _META_UI_TEXTS:
            continue
        real_msgs.append({"sender": sender, "text": text})

    out = {
        "quote_updated": False,
        "should_reply": False,
        "reply_text": "",
        "needs_human": False,
        "needs_human_reason": "",
        "inbound_hash": "",
        "last_inbound_text": "",
    }
    if not real_msgs:
        return out

    them_msgs = [m for m in real_msgs if m["sender"] == "them"]
    if not them_msgs:
        return out

    last_inbound = them_msgs[-1]["text"]
    in_hash = hashlib.sha256(f"{thread_id}|{last_inbound}".encode("utf-8")).hexdigest()[:16]
    out["inbound_hash"] = in_hash
    out["last_inbound_text"] = last_inbound

    if state.get("last_hash", {}).get(thread_id) == in_hash:
        return out

    them_joined = "\n".join(m["text"] for m in them_msgs[-6:])
    quote = dumptruck_llm.extract_quote_from_text(them_joined, backend=backend, use_llm=use_llm)
    out["quote_updated"] = apply_extracted_quote(lead, quote)

    if real_msgs[-1]["sender"] == "me":
        return out

    if dumptruck_safety.is_ai_bot_message(last_inbound) or dumptruck_safety.is_ack_only(last_inbound):
        return out

    if dumptruck_safety.has_media_attachment(attachments, text=last_inbound):
        out["needs_human"] = True
        out["needs_human_reason"] = "media_or_ratecard_attachment"
        return out

    missing = missing_quote_fields(lead)
    grade = grade_rental_lead(lead)
    need_negotiate = (
        grade["tier"] == "negotiate"
        and not bool((state.get("negotiate_sent") or {}).get(thread_id))
    )
    if not missing and not need_negotiate:
        return out

    if dumptruck_state.daily_reply_count(state, thread_id, today) >= max_daily_replies:
        return out

    draft_res = dumptruck_llm.draft_messenger_reply(
        lead,
        real_msgs[-8:],
        missing,
        negotiate_price=need_negotiate,
        backend=backend,
        use_llm=use_llm,
    )
    reply_text = str(draft_res.get("reply") or "").strip()
    if draft_res.get("needs_human"):
        out["needs_human"] = True
        out["needs_human_reason"] = str(draft_res.get("reason") or "complex_question")
    if reply_text:
        ok_v, _ = dumptruck_safety.validate_outbound_reply(reply_text)
        if ok_v:
            out["should_reply"] = True
            out["reply_text"] = reply_text
            out["negotiated_price"] = need_negotiate
    return out


async def _collect_messenger_threads(cdp: CDPSession, limit: int) -> list[dict[str, str]]:
    list_js = f"""(function(){{
      var out = [];
      var seen = {{}};
      var links = Array.prototype.slice.call(document.querySelectorAll('a[href*="/messages/"]'));
      for (var i = 0; i < links.length && out.length < {limit}; i++) {{
        var h = links[i].href || '';
        if (h.indexOf('/t/') === -1) continue;
        var name = (links[i].innerText || '').trim().split('\\n')[0].trim();
        if (seen[h]) continue;
        seen[h] = true;
        out.push({{ url: h, display_name: name }});
      }}
      return out;
    }})()"""
    raw = await cdp.eval(list_js) or []
    cleaned: list[dict[str, str]] = []
    seen_tids: set[str] = set()
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "")
            tid = dumptruck_safety.extract_messenger_thread_id(url)
            if not tid or tid in seen_tids:
                continue
            seen_tids.add(tid)
            cleaned.append(
                {
                    "thread_id": tid,
                    "url": url,
                    "display_name": str(item.get("display_name") or "").strip(),
                }
            )
    return cleaned


async def run_inbox(args: argparse.Namespace) -> dict[str, Any]:
    port = int(args.port)
    leads_csv = Path(getattr(args, "csv", DEFAULT_LEADS_CSV))
    state_path = Path(getattr(args, "state_path", dumptruck_state.DEFAULT_STATE_FILE))
    lock_path = Path(getattr(args, "lock_path", dumptruck_lock.DEFAULT_LOCK_FILE))
    base_dir = _resolve_base_dir(args)
    limit = int(getattr(args, "limit", 15))
    max_replies = int(getattr(args, "max_replies", 6))
    send = bool(getattr(args, "send", False))
    use_llm = not bool(getattr(args, "no_llm", False))
    backend = str(getattr(args, "backend", "qwen"))

    state = dumptruck_state.load_state(state_path)
    today = datetime.date.today().isoformat()
    summary = {"scanned": 0, "matched": 0, "quotes_updated": 0, "replied": 0, "needs_human": 0, "stop": ""}

    prot_cd, prot_why = dumptruck_state.is_protected_cooldown_active(state)
    if prot_cd and not getattr(args, "ignore_pause", False):
        print(f"[Inbox] Skipped (protected cooldown: {prot_why})")
        summary["stop"] = f"cooldown active: {prot_why}"
        return summary

    if send:
        paused, why = dumptruck_safety.is_automation_paused(base_dir, state)
        if paused and not getattr(args, "ignore_pause", False):
            print(f"[Inbox] Skipped live replies (paused: {why})")
            summary["stop"] = why
            return summary

    with dumptruck_lock.cdp_lock("inbox", lock_file=lock_path) as acquired:
        if not acquired:
            print("[Inbox] Skipped: Chrome :9227 lock held by another job.")
            summary["stop"] = "locked"
            return summary

        tab = ensure_chrome_online(port, profile_dir=resolve_profile_dir(getattr(args, "profile_dir", "")))
        leads = load_leads_csv(leads_csv)

        async with CDPSession(tab["webSocketDebuggerUrl"]) as cdp:
            threads: list[dict[str, str]] = []
            seen_ids: set[str] = set()

            for inbox_url, ctx_label in (
                (FACEBOOK_MESSAGES_URL, "messages/t"),
                (FACEBOOK_REQUESTS_URL, "messages/requests"),
            ):
                url = await cdp.navigate(inbox_url, wait_s=4.0)
                url, txt = await cdp.page_url_and_text()
                gate = _handle_fb_gate(state, url, page_text=txt, context=ctx_label, state_path=state_path)
                if gate:
                    summary["stop"] = gate
                    return summary
                await _dismiss_fb_scam_modal(cdp)
                for th in await _collect_messenger_threads(cdp, limit=limit):
                    if th["thread_id"] not in seen_ids:
                        seen_ids.add(th["thread_id"])
                        threads.append(th)

            for th in threads[:limit]:
                summary["scanned"] += 1
                tid = th["thread_id"]
                disp = th["display_name"]
                lead = match_thread_to_lead(tid, disp, leads, state)
                if lead is None:
                    continue

                summary["matched"] += 1
                if tid and not lead.get("Messenger_Thread_ID"):
                    lead["Messenger_Thread_ID"] = tid
                    state.setdefault("thread_to_lead", {})[tid] = lead["Operator_Name"]

                t_url = th["url"] or f"https://www.facebook.com/messages/t/{tid}"
                if not dumptruck_safety.is_allowed_facebook_url(t_url):
                    continue
                await cdp.navigate(t_url, wait_s=3.5)
                u_cur, t_cur = await cdp.page_url_and_text()
                gate = _handle_fb_gate(state, u_cur, page_text=t_cur, context=f"thread:{tid}", state_path=state_path)
                if gate:
                    summary["stop"] = gate
                    break
                await _dismiss_fb_scam_modal(cdp)

                read_js = """(function(){
                  var main = document.querySelector('div[role="main"]') || document.body;
                  var mainRect = main.getBoundingClientRect();
                  var midX = mainRect.left + (mainRect.width * 0.52);
                  var rows = Array.prototype.slice.call(main.querySelectorAll('div[role="row"]'));
                  var msgs = [];
                  for (var i = 0; i < rows.length; i++) {
                    var rowTextAll = (rows[i].innerText || '').toLowerCase();
                    var isOutgoingHint = (rowTextAll.indexOf('you sent') === 0 || rowTextAll.indexOf('\\nyou sent') !== -1);
                    var bubbles = Array.prototype.slice.call(rows[i].querySelectorAll('div[dir="auto"]'));
                    for (var b = 0; b < bubbles.length; b++) {
                      var t = (bubbles[b].innerText || '').trim();
                      if (!t || t.length < 2 || t.length > 1500) continue;
                      var tl = t.toLowerCase();
                      if (tl === 'you sent' || tl === 'delivered' || tl === 'sent' || tl === 'seen' || tl === 'active now') continue;
                      var br = bubbles[b].getBoundingClientRect();
                      if (br.width < 10 || br.height < 10) continue;
                      var sender = (isOutgoingHint || (br.left > midX)) ? 'me' : 'them';
                      msgs.push({ sender: sender, text: t });
                    }
                  }
                  var atts = [];
                  var files = Array.prototype.slice.call(main.querySelectorAll('a[download], a[href*=".pdf"], a[href*=".xlsx"], img[alt*="Open photo"]'));
                  for (var j = 0; j < files.length; j++) {
                    atts.push({ type: 'file', name: files[j].getAttribute('alt') || files[j].getAttribute('download') || files[j].href || 'attachment' });
                  }
                  return { messages: msgs.slice(-14), attachments: atts.slice(-4) };
                })()"""
                convo_data = await cdp.eval(read_js) or {}
                raw_msgs = convo_data.get("messages") or []
                raw_atts = convo_data.get("attachments") or []
                if not raw_msgs:
                    continue

                ev = evaluate_inbox_thread(
                    lead=lead,
                    thread_id=tid,
                    messages=raw_msgs,
                    attachments=raw_atts,
                    state=state,
                    today=today,
                    backend=backend,
                    use_llm=use_llm,
                )
                if not ev["inbound_hash"]:
                    continue

                if ev["quote_updated"]:
                    summary["quotes_updated"] += 1
                    save_leads_csv(leads_csv, leads)
                    dumptruck_hub_client.push_leads([lead], base_dir=base_dir)
                    dumptruck_hub_client.report_event(
                        level="info",
                        step="inbox",
                        operator_name=lead.get("Operator_Name") or "",
                        message=f"Quote updated from Messenger ({lead.get('Rate_PHP_Per_Day') or lead.get('Rate_PHP_Per_Trip') or lead.get('Rate_PHP_Per_Month') or 'details'})",
                        detail=tid,
                        base_dir=base_dir,
                    )

                dumptruck_state.append_transcript(
                    state,
                    {
                        "at": datetime.datetime.now().isoformat(timespec="seconds"),
                        "thread_id": tid,
                        "operator": lead["Operator_Name"],
                        "last_message": ev["last_inbound_text"][:400],
                    },
                )

                if ev["needs_human"]:
                    dumptruck_state.flag_needs_human(
                        state,
                        {
                            "at": datetime.datetime.now().isoformat(timespec="seconds"),
                            "thread_id": tid,
                            "operator": lead["Operator_Name"],
                            "reason": ev["needs_human_reason"] or "needs_human",
                            "snippet": ev["last_inbound_text"][:200],
                        },
                    )
                    summary["needs_human"] += 1

                if ev["should_reply"] and summary["replied"] < max_replies:
                    reply_text = ev["reply_text"]
                    if send:
                        ok_s, st_s, _ = await _send_messenger_dm_from_profile_or_thread(
                            cdp,
                            "",
                            tid,
                            reply_text,
                            send=True,
                            state=state,
                            state_path=state_path,
                            context=f"inbox-reply:{tid}",
                        )
                        if st_s.startswith("gate:"):
                            summary["stop"] = st_s.split(":", 1)[1]
                            break
                        if ok_s:
                            dumptruck_state.record_reply_sent(state, tid, today)
                            if ev.get("negotiated_price"):
                                state.setdefault("negotiate_sent", {})[tid] = today
                            lead["Outreach_Status"] = (
                                lead.get("Outreach_Status") if lead.get("Outreach_Status") == "Quoted" else "Replied"
                            )
                            save_leads_csv(leads_csv, leads)
                            dumptruck_hub_client.push_leads([lead], base_dir=base_dir)
                            summary["replied"] += 1
                            print(f"  [Inbox Reply Sent -> {lead['Operator_Name']}] {reply_text[:100]}")
                    else:
                        print(f"  [Inbox Dry-Run -> {lead['Operator_Name']}] {reply_text[:120]}")

                state.setdefault("last_hash", {})[tid] = ev["inbound_hash"]
                dumptruck_state.save_state(state, state_path)

    print(f"[Inbox] Summary: {summary}")
    return summary


async def run_reply(args: argparse.Namespace) -> int:
    port = int(args.port)
    leads_csv = Path(getattr(args, "csv", DEFAULT_LEADS_CSV))
    state_path = Path(getattr(args, "state_path", dumptruck_state.DEFAULT_STATE_FILE))
    lock_path = Path(getattr(args, "lock_path", dumptruck_lock.DEFAULT_LOCK_FILE))
    base_dir = _resolve_base_dir(args)
    operator_q = (args.operator or "").strip().lower()
    message = (args.message or "").strip()
    send = bool(getattr(args, "send", False))

    if not operator_q:
        print("[ERROR] --operator cannot be blank.", file=sys.stderr)
        return 1

    ok_v, err = dumptruck_safety.validate_outbound_reply(message)
    if not ok_v:
        print(f"[BLOCKED] Outbound reply rejected by safety validator: {err}", file=sys.stderr)
        return 1

    state = dumptruck_state.load_state(state_path)
    prot_cd, prot_why = dumptruck_state.is_protected_cooldown_active(state)
    if prot_cd and not getattr(args, "ignore_pause", False):
        print(f"[BLOCKED] Protected Facebook cooldown active: {prot_why}", file=sys.stderr)
        return 2

    if send:
        paused, why = dumptruck_safety.is_automation_paused(base_dir, state)
        if paused and not getattr(args, "ignore_pause", False):
            print(f"[BLOCKED] Automation paused: {why}", file=sys.stderr)
            return 1

    leads = load_leads_csv(leads_csv)
    target = next((r for r in leads if operator_q in (r.get("Operator_Name") or "").lower()), None)
    if not target:
        print(f"[ERROR] Operator matching '{args.operator}' not found in {leads_csv.name}.", file=sys.stderr)
        return 1

    with dumptruck_lock.cdp_lock("reply", lock_file=lock_path) as acquired:
        if not acquired:
            print("[Reply] Skipped: Chrome :9227 lock held.")
            return 1
        tab = ensure_chrome_online(port, profile_dir=resolve_profile_dir(getattr(args, "profile_dir", "")))
        async with CDPSession(tab["webSocketDebuggerUrl"]) as cdp:
            ok_s, st_s, tid = await _send_messenger_dm_from_profile_or_thread(
                cdp,
                target.get("Author_Profile_URL") or "",
                target.get("Messenger_Thread_ID") or "",
                message,
                send=send,
                state=state,
                state_path=state_path,
                context=f"reply:{target['Operator_Name']}",
                operator_name=target.get("Operator_Name") or "",
            )
            if st_s.startswith("gate:"):
                return 2 if "checkpoint" in st_s else 1
            if tid and not target.get("Messenger_Thread_ID"):
                target["Messenger_Thread_ID"] = tid
                save_leads_csv(leads_csv, leads)
            print(f"[Reply -> {target['Operator_Name']}] {st_s} (ok={ok_s})")
            return 0 if ok_s else 1


async def run_auto(args: argparse.Namespace) -> int:
    groups = load_groups_csv(Path(getattr(args, "groups_csv", DEFAULT_GROUPS_CSV)))
    if not groups:
        _, stop_g = await run_discover_groups(args)
        if stop_g:
            return 2 if "checkpoint" in stop_g else 1
    _, stop_s = await run_search(args)
    if stop_s:
        return 2 if "checkpoint" in stop_s else 1
    eres = await run_engage(args)
    stop_e = str(eres.get("stop") or "")
    if stop_e and "daily_cap" not in stop_e:
        return 2 if "checkpoint" in stop_e else 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="18 CBM Dump Truck Facebook Groups & Messenger Sourcing Agent")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help="Chrome CDP port (default 9227)")
    p.add_argument("--profile-dir", default="", help="Dedicated Chrome profile path override")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("launch", help="Launch dedicated Facebook Chrome on port 9227")
    sub.add_parser("status", help="Show Chrome CDP, FB groups, and 18 CBM shortlist counts")
    sub.add_parser("check-login", help="Check Facebook login/checkpoint state on Chrome :9227")

    p_disc = sub.add_parser("discover-groups", help="Discover PH dump truck Facebook groups")
    p_disc.add_argument("--query", default="", help="Optional single group search query")
    p_disc.add_argument("--max-queries", type=int, default=4)
    p_disc.add_argument("--scrolls", type=int, default=3)
    p_disc.add_argument("--no-joined", action="store_true")
    p_disc.add_argument("--seed-only", action="store_true")

    p_search = sub.add_parser("search", help="Search ALL FB groups + global posts for 18 CBM dump trucks for rent")
    p_search.add_argument("--query", default="18 cbm dump truck for rent")
    p_search.add_argument("--max-groups", type=int, default=5)
    p_search.add_argument("--scrolls", type=int, default=3)
    p_search.add_argument("--groups-only", action="store_true")
    p_search.add_argument("--no-pages", action="store_true", help="Skip Facebook Business Pages search")
    p_search.add_argument("--no-marketplace", action="store_true", help="Skip Facebook Marketplace search")
    p_search.add_argument("--backend", default="qwen")
    p_search.add_argument("--no-llm", action="store_true")
    p_search.add_argument("--ignore-pause", action="store_true")

    p_eng = sub.add_parser("engage", help="Comment on matching FB group posts + send Messenger DM")
    p_eng.add_argument("--mode", choices=["both", "comment", "dm"], default="both")
    p_eng.add_argument("--operator", default="")
    p_eng.add_argument("--limit", type=int, default=2)
    p_eng.add_argument("--daily-cap", type=int, default=resolve_daily_cap())
    p_eng.add_argument("--delay", type=float, default=resolve_send_delay())
    p_eng.add_argument("--backend", default="qwen")
    p_eng.add_argument("--no-llm", action="store_true")
    p_eng.add_argument("--preview-only", action="store_true")
    p_eng.add_argument("--send", action="store_true")
    p_eng.add_argument("--yes", action="store_true")
    p_eng.add_argument("--ignore-pause", action="store_true")

    p_inb = sub.add_parser("inbox", help="Watch Facebook Messenger for replies & extract PHP rental quotes")
    p_inb.add_argument("--limit", type=int, default=15)
    p_inb.add_argument("--max-replies", type=int, default=6)
    p_inb.add_argument("--backend", default="qwen")
    p_inb.add_argument("--no-llm", action="store_true")
    p_inb.add_argument("--send", action="store_true")
    p_inb.add_argument("--ignore-pause", action="store_true")

    p_rep = sub.add_parser("reply", help="Send a validated manual follow-up in Facebook Messenger")
    p_rep.add_argument("--operator", required=True)
    p_rep.add_argument("--message", required=True)
    p_rep.add_argument("--send", action="store_true")
    p_rep.add_argument("--ignore-pause", action="store_true")

    p_auto = sub.add_parser("auto", help="One-step: discover groups + search 18 CBM posts + comment/DM engage")
    p_auto.add_argument("--query", default="18 cbm dump truck for rent")
    p_auto.add_argument("--max-queries", type=int, default=3)
    p_auto.add_argument("--max-groups", type=int, default=5)
    p_auto.add_argument("--scrolls", type=int, default=3)
    p_auto.add_argument("--mode", choices=["both", "comment", "dm"], default="both")
    p_auto.add_argument("--limit", type=int, default=2)
    p_auto.add_argument("--daily-cap", type=int, default=resolve_daily_cap())
    p_auto.add_argument("--delay", type=float, default=resolve_send_delay())
    p_auto.add_argument("--backend", default="qwen")
    p_auto.add_argument("--no-llm", action="store_true")
    p_auto.add_argument("--send", action="store_true")
    p_auto.add_argument("--yes", action="store_true")
    p_auto.add_argument("--ignore-pause", action="store_true")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.cmd == "launch":
        return run_launch(args)
    if args.cmd == "status":
        return run_status(args)
    if args.cmd == "check-login":
        return asyncio.run(run_check_login(args))
    if args.cmd == "discover-groups":
        asyncio.run(run_discover_groups(args))
        return 0
    if args.cmd == "search":
        asyncio.run(run_search(args))
        return 0
    if args.cmd == "engage":
        asyncio.run(run_engage(args))
        return 0
    if args.cmd == "inbox":
        asyncio.run(run_inbox(args))
        return 0
    if args.cmd == "reply":
        return asyncio.run(run_reply(args))
    if args.cmd == "auto":
        return asyncio.run(run_auto(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
