"""Dual-backend LLM client, PHP rental quote parser, and Taglish drafter for Dump Truck Agent."""
from __future__ import annotations

import difflib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import dumptruck_paths
from dumptruck_safety import (
    heuristic_screen_post,
    is_wing_type_text,
    load_approved_rules,
    validate_outbound_comment,
    validate_outbound_reply,
)

BASE_DIR = dumptruck_paths.get_app_dir()
DEFAULT_SPEC_FILE = BASE_DIR / "rental_spec.txt"
DEFAULT_TEMPLATE_FILE = BASE_DIR / "inquiry_template.txt"
DEFAULT_QWEN_INSTRUCTIONS_FILE = BASE_DIR / "docs" / "Qwen Outreach Instructions.md"
DEFAULT_QWEN_MODEL = os.environ.get("DUMPTRUCK_QWEN_MODEL", "qwen3.8-flash")
DEFAULT_QWEN_BASE_URL = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
DEFAULT_AGY_MODEL = os.environ.get("DUMPTRUCK_AGY_MODEL", "gemini-4-hydrogen-high")
MIN_CAPACITY_CBM = 18
TARGET_RATE_PHP = 15000

_FALLBACK_COMMENTS = [
    "Hi po, interested po kami sa 18 CBM dump truck for rent. Pwede po malaman monthly/daily/per-trip rate, kung may driver at diesel, ilan available units, at location? Nag-PM na rin po kami sa Messenger.",
    "Hello po! Available pa po ba yung 18 CBM dump truck for rent? Pa-share po ng rate (dry/wet lease), unit count, at garage location. Nag-message po kami sa Messenger, salamat!",
]
_FALLBACK_DMS = [
    "Hi po! Nakita po namin post niyo sa FB group tungkol sa 18 CBM dump truck for rent. Pwede po makahingi ng rate (monthly/daily/per trip), kung kasama driver & diesel, ilan available units, at location ng garahe? Salamat po!",
    "Hello po! Inquiring po sa 18 CBM dump truck rental niyo. Magkano po rate (dry vs wet lease), ilang units available, anong brand/wheeler (10W/12W), at saan po nakagarahe? Thank you po!",
]


def _parse_dotenv(path: Path) -> dict[str, str]:
    vals: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return vals
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        if k:
            vals[k] = v
    return vals


def _default_hermes_env_candidates() -> list[Path]:
    candidates: list[Path] = [BASE_DIR / ".env"]
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            root = Path(local_app) / "hermes"
            candidates.append(root / "profiles" / "dump-truck-agent" / ".env")
            candidates.append(root / "profiles" / "warehouse-agent" / ".env")
            candidates.append(root / ".env")
    else:
        candidates.append(Path.home() / ".hermes" / "profiles" / "dump-truck-agent" / ".env")
        candidates.append(Path.home() / ".hermes" / ".env")
    return candidates


def load_qwen_credentials(env_path: Path | None = None) -> tuple[str, str]:
    """Load `(api_key, base_url)` from process env, project `.env`, or Hermes profiles."""
    file_vals: dict[str, str] = {}
    paths = [Path(env_path)] if env_path else _default_hermes_env_candidates()
    for p in paths:
        if p.exists():
            for k, v in _parse_dotenv(p).items():
                if v:
                    file_vals.setdefault(k, v)

    api_key = (
        os.environ.get("ALIBABA_TOKEN_PLAN_API_KEY")
        or os.environ.get("DASHSCOPE_API_KEY")
        or file_vals.get("ALIBABA_TOKEN_PLAN_API_KEY")
        or file_vals.get("DASHSCOPE_API_KEY")
        or ""
    ).strip()

    base_url = (
        os.environ.get("ALIBABA_TOKEN_PLAN_BASE_URL")
        or os.environ.get("DASHSCOPE_BASE_URL")
        or file_vals.get("ALIBABA_TOKEN_PLAN_BASE_URL")
        or file_vals.get("DASHSCOPE_BASE_URL")
        or DEFAULT_QWEN_BASE_URL
    ).strip().rstrip("/")

    return api_key, base_url


def resolve_agy_exe() -> str:
    override = os.environ.get("AGY_EXE") or os.environ.get("ANTIGRAVITY_COMMAND")
    if override and Path(override).exists():
        return override
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        cand = Path(local_app) / "agy" / "bin" / "agy.EXE" if local_app else None
        if cand and cand.exists():
            return str(cand)
    return shutil.which("agy") or shutil.which("agy.EXE") or "agy"


def call_qwen_text(
    prompt: str,
    *,
    system: str = "",
    model: str | None = None,
    timeout: int = 90,
    temperature: float = 0.2,
    env_path: Path | None = None,
) -> str:
    api_key, base_url = load_qwen_credentials(env_path)
    if not api_key:
        raise RuntimeError("Missing Qwen API key (ALIBABA_TOKEN_PLAN_API_KEY / DASHSCOPE_API_KEY).")
    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    body = json.dumps(
        {
            "model": model or DEFAULT_QWEN_MODEL,
            "messages": messages,
            "temperature": float(temperature),
            "enable_thinking": False,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"Qwen HTTP {exc.code}: {err_body}") from exc

    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("Qwen returned empty choices.")
    return str((choices[0].get("message") or {}).get("content") or "").strip()


def call_agy_text(prompt: str, *, system: str = "", model: str | None = None, timeout: int = 120) -> str:
    full_prompt = f"{system}\n\n{prompt}".strip() if system else prompt
    exe = resolve_agy_exe()
    with tempfile.TemporaryDirectory(prefix="dumptruck_agy_") as tmpdir:
        proc = subprocess.run(
            [
                exe,
                "--disable-slash-commands",
                "--model",
                model or DEFAULT_AGY_MODEL,
                "--output-format",
                "json",
                full_prompt,
            ],
            cwd=tmpdir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    if proc.returncode != 0:
        raise RuntimeError(f"agy.EXE exit {proc.returncode}: {(proc.stderr or proc.stdout)[:300]}")
    raw = (proc.stdout or "").strip()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return str(parsed.get("result") or parsed.get("text") or parsed.get("content") or raw).strip()
    except Exception:
        pass
    return raw


def call_llm_text(
    prompt: str,
    *,
    system: str = "",
    backend: str = "qwen",
    model: str | None = None,
    timeout: int = 90,
    temperature: float = 0.2,
    env_path: Path | None = None,
) -> str:
    chosen = (backend or "qwen").lower().strip()
    if chosen == "agy":
        return call_agy_text(prompt, system=system, model=model, timeout=timeout)
    try:
        return call_qwen_text(
            prompt,
            system=system,
            model=model,
            timeout=timeout,
            temperature=temperature,
            env_path=env_path,
        )
    except Exception as qwen_exc:
        if chosen == "auto":
            try:
                return call_agy_text(prompt, system=system, timeout=timeout)
            except Exception:
                raise qwen_exc
        raise


def _parse_json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        return {}
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        m = re.search(r"\{.*\}", text, flags=re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
                return obj if isinstance(obj, dict) else {}
            except Exception:
                pass
    return {}


def load_rental_spec(spec_path: Path | None = None) -> str:
    p = Path(spec_path) if spec_path else DEFAULT_SPEC_FILE
    if not p.exists():
        return "REQUIRED_TRUCK: 18 CBM (18bm) Dump Truck for rent (10W/12W) in the Philippines."
    return p.read_text(encoding="utf-8", errors="replace").strip()


def load_qwen_outreach_instructions(instructions_path: Path | None = None) -> str:
    """Load the live editable Obsidian instruction note (`docs/Qwen Outreach Instructions.md`) for Qwen."""
    candidates = [Path(instructions_path)] if instructions_path else [
        DEFAULT_QWEN_INSTRUCTIONS_FILE,
        dumptruck_paths.get_bundle_dir() / "defaults" / "docs" / "Qwen Outreach Instructions.md",
        dumptruck_paths.get_bundle_dir() / "docs" / "Qwen Outreach Instructions.md",
    ]
    for p in candidates:
        if p.exists() and p.is_file():
            raw = p.read_text(encoding="utf-8", errors="replace").strip()
            # Strip Obsidian YAML frontmatter so Qwen receives clean instructions
            if raw.startswith("---"):
                parts = raw.split("---", 2)
                if len(parts) == 3:
                    raw = parts[2].strip()
            return raw[:4500]
    return (
        "Write natural, non-repetitive Filipino Taglish outreach for 10-wheeler standard dump truck rental "
        "(>=18 CBM, NO wing type, target <= PHP 15,000). Reference the operator's post details, never clone templates, "
        "never use numbered checklists on cold DMs, and never include links or phone numbers."
    )


OUTREACH_STYLES: tuple[tuple[str, str], ...] = (
    ("casual_boss", "Casual friendly Pinoy logistics tone using 'Boss' or 'Sir', warm and natural, 2 short sentences."),
    ("polite_taglish", "Polite Taglish procurement staff ('Hi po / Hello po'), clear and conversational."),
    ("unit_specific", "Start immediately by referencing the specific truck brand/capacity seen in the post."),
    ("location_first", "Open by asking about availability in the operator's area/location."),
    ("short_direct", "Ultra-concise 1-2 line inquiry with zero fluff, high reply rate."),
    ("budget_friendly", "Politely ask for their best/lowest daily or monthly project rate for a 10W 18 CBM+ dump truck without mentioning a hard price cap yet."),
    ("warm_formal", "Professional Filipino company buyer tone ('Good day po, inquiring for our project...')."),
    ("curious_availability", "Ask first how many 10W dump truck units are currently vacant/ready to haul."),
    ("conversational_short", "Natural chatty Tagalog ('Kamusta po, tanong ko lang kung bakante pa...')."),
    ("fleet_check", "Ask if they have 18-22 CBM standard dump body units (not wing type) ready for deployment."),
    ("rate_opener", "Politely open straight with the rate & whether driver/diesel are included."),
    ("page_inquiry", "Natural Facebook Business Page inquiry tone ('Hi team / Hello po, mag-inquire lang sa rental...')."),
)


def message_similarity(a: str, b: str) -> float:
    """Normalized similarity ratio [0.0..1.0] to catch copy-paste or near-duplicate outreach texts."""
    na = re.sub(r"[^a-z0-9\s]", " ", (a or "").lower())
    nb = re.sub(r"[^a-z0-9\s]", " ", (b or "").lower())
    na = re.sub(r"\s+", " ", na).strip()
    nb = re.sub(r"\s+", " ", nb).strip()
    if not na or not nb:
        return 0.0
    char_sim = difflib.SequenceMatcher(None, na, nb).ratio()
    wa, wb = set(na.split()), set(nb.split())
    jacc = len(wa & wb) / max(1, len(wa | wb))
    return max(char_sim, jacc)


def is_too_similar_to_recent(
    candidate: str,
    recent_messages: list[str] | None,
    *,
    threshold: float = 0.55,
) -> tuple[bool, float]:
    """Return `(too_similar, max_similarity)` against recent sent messages."""
    best = 0.0
    for prev in recent_messages or []:
        sim = message_similarity(candidate, prev)
        if sim > best:
            best = sim
    return best >= threshold, round(best, 3)


def _short_operator_salutation(lead_row: dict[str, Any]) -> str:
    raw = str(lead_row.get("Operator_Name") or "").strip()
    if not raw or raw.lower() in ("facebook operator", "anonymous participant", "group member"):
        return ""
    # Use first name for people, or short name for businesses
    tokens = raw.split()
    if any(w in raw.lower() for w in ("rental", "trucking", "hauling", "corp", "services", "enterprises", "sales", "trading")):
        return " ".join(tokens[:2])
    return tokens[0]


def _build_dynamic_fallback_outreach(
    channel: str,
    lead_row: dict[str, Any],
    variant_index: int = 0,
    recent_messages: list[str] | None = None,
) -> str:
    """Generate a natural, varied, non-cloning Taglish comment or cold DM when Qwen is unavailable."""
    name = _short_operator_salutation(lead_row)
    cap_raw = str(lead_row.get("Truck_Capacity_CBM") or "").strip()
    cap_txt = f"{cap_raw} CBM" if cap_raw and "cbm" not in cap_raw.lower() else (cap_raw or "18 CBM+")
    if "18" not in cap_txt and not re.search(r"\d", cap_txt):
        cap_txt = "18 CBM+"
    truck_raw = str(lead_row.get("Truck_Type") or "").strip()
    truck_hint = truck_raw if truck_raw and "unspecified" not in truck_raw.lower() else "10W dump truck"
    loc_raw = str(lead_row.get("Location") or "").strip()
    loc_ok = bool(loc_raw and loc_raw.lower() not in ("philippines", "philippines (implied by context)", "ph", "unknown"))
    loc_phrase = f" sa {loc_raw}" if loc_ok else ""
    hi_name = f" {name}" if name else ""

    if channel == "comment":
        pool = [
            f"Boss{hi_name}, available pa po ba yung {truck_hint} ({cap_txt}){loc_phrase}? Nag-PM po ako sa Messenger.",
            f"Hi{hi_name} po! Inquire lang po sa {cap_txt} {truck_hint} for rent{loc_phrase}. Pa-check po ng message request, salamat!",
            f"Good day{hi_name} po, open pa po ba yung {cap_txt} dump truck rental niyo{loc_phrase}? Nag-message po ako para sa rate.",
            f"Hello{hi_name}! Pwede po pa-share ng rate para sa {cap_txt} standard dump truck{loc_phrase}? Nag-send na po ako ng PM.",
            f"Sir/Ma'am{hi_name}, bakante pa po ba ang {truck_hint} ({cap_txt}){loc_phrase}? Message ko po kayo sa inbox.",
            f"Kamusta po{hi_name}, naghahanap po kami ng {cap_txt} dump truck (hindi wing type){loc_phrase}. Nag-PM po ako!",
            f"Hi po{hi_name}, magkano po rate ng {cap_txt} {truck_hint} niyo{loc_phrase}? Nag-inquire na rin po ako sa Messenger.",
            f"Bossing{hi_name}, available pa ba for rent yung {cap_txt} dump body{loc_phrase}? Pa-check po PM salamat!",
            f"Good pm po{hi_name}! Interested kami sa {cap_txt} {truck_hint}{loc_phrase}, nag-iwan po ako ng message sa inbox.",
            f"Hello po{hi_name}, tanong ko lang kung ready to deploy pa yung {cap_txt} dump truck{loc_phrase}? Nag-PM na po ako.",
            f"Sir{hi_name}, magkano po daily/monthly rate ng {cap_txt} dump truck niyo{loc_phrase}? Pa-check po ng Messenger.",
            f"Hi{hi_name}, inquiring lang po sa {truck_hint} ({cap_txt}) for hauling{loc_phrase}. Sent you a DM po!",
        ]
    else:
        pool = [
            f"Hi{hi_name} po! Nakita ko post niyo about sa {truck_hint}{loc_phrase}. Naghahanap kami ng 10W standard dump truck ({cap_txt}, hindi wing type) — available pa po ba at magkano po daily or monthly rate niyo?",
            f"Hello{hi_name}, mag-inquire lang po sa {truck_hint} ({cap_txt}) for rent{loc_phrase}. Available pa po ba units niyo at magkano po ang rate (with/without driver & diesel)?",
            f"Boss{hi_name}, kamusta po? Tanong lang kung bakante pa yung {cap_txt} dump truck niyo{loc_phrase} (hindi wing van) at magkano po ang rental rate?",
            f"Good day{hi_name} po! Nagso-source po kami ng {cap_txt} 10-wheeler dump body{loc_phrase}. Pwede po malaman best PHP rate niyo at kung ilang units ang ready to deploy?",
            f"Hi po{hi_name}, saw your listing for {truck_hint}{loc_phrase}. Looking for {cap_txt} standard dump truck (no wing type) — pwede po makahingi ng daily/per-trip or monthly quote?",
            f"Sir/Ma'am{hi_name}, available pa po ba yung {cap_txt} dump truck rental niyo{loc_phrase}? Pa-share naman po ng rate at kung saan garahe ng units, salamat!",
            f"Hello po{hi_name}! Interested kami mag-rent ng {cap_txt} 10W dump truck{loc_phrase} (standard dump body lang po). Magkano po daily/per-trip rate niyo at kasama na po ba driver?",
            f"Kamusta{hi_name} po! Inquiring sa {truck_hint} ({cap_txt}) for rent{loc_phrase}. Ano pong best rate at inclusions niyo (driver/diesel)?",
            f"Good pm{hi_name} po, tanong ko lang kung may available kayong {cap_txt} 10-wheeler dump truck{loc_phrase}? Pwede po pa-send ng rate at kung wet or dry lease?",
            f"Hi{hi_name}, naghahanap po kami ng {cap_txt} pataas na dump truck (hindi wing type){loc_phrase}. Magkano po pa-rent niyo at ilan units pa ang bakante ngayon?",
            f"Boss{hi_name}, pwede po makahingi ng quotation para sa {truck_hint} ({cap_txt}){loc_phrase}? Pa-advice na rin po ng best rate at kung may driver/fuel.",
            f"Hello{hi_name} po! Open pa po ba for hauling yung {cap_txt} dump truck niyo{loc_phrase}? Pa-share po ng best rate at location ng garahe para maisama namin sa shortlist.",
        ]

    # Pick least-similar candidate starting from rotated variant_index
    n = len(pool)
    ordered = [pool[(variant_index + i) % n] for i in range(n)]
    if not recent_messages:
        return ordered[0]
    best_msg = ordered[0]
    best_sim = 2.0
    for cand in ordered:
        too_sim, sim = is_too_similar_to_recent(cand, recent_messages, threshold=0.55)
        if not too_sim:
            return cand
        if sim < best_sim:
            best_sim = sim
            best_msg = cand
    return best_msg


def load_inquiry_templates(template_path: Path | None = None) -> dict[str, list[str]]:
    p = Path(template_path) if template_path else DEFAULT_TEMPLATE_FILE
    comments: list[str] = []
    dms: list[str] = []
    if p.exists():
        current_kind = ""
        buf: list[str] = []

        def _flush():
            nonlocal buf
            txt = "\n".join(buf).strip()
            if txt:
                if current_kind == "comment":
                    comments.append(txt)
                elif current_kind == "dm":
                    dms.append(txt)
            buf = []

        for raw_line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = raw_line.strip()
            if stripped.startswith("#"):
                continue
            m = re.match(r"^\[(COMMENT|DM)_\d+\]$", stripped, re.I)
            if m:
                _flush()
                current_kind = m.group(1).lower()
                continue
            if current_kind:
                buf.append(raw_line)
        _flush()

    return {
        "comment": comments or list(_FALLBACK_COMMENTS),
        "dm": dms or list(_FALLBACK_DMS),
    }


def pick_rotated_template(
    kind: str,
    index: int,
    template_path: Path | None = None,
    context: dict[str, str] | None = None,
) -> str:
    tpls = load_inquiry_templates(template_path)
    bucket = tpls.get(kind.lower(), _FALLBACK_DMS)
    raw = bucket[int(index) % len(bucket)]
    ctx = {"capacity": "18 CBM", "location_hint": "", "group_name": ""}
    if context:
        ctx.update({k: str(v or "") for k, v in context.items()})
    try:
        return raw.format(**ctx).strip()
    except Exception:
        return raw.strip()


def _parse_php_number(num_str: str, has_k: bool) -> str:
    clean = re.sub(r"[^0-9.]", "", num_str or "")
    if not clean:
        return ""
    try:
        val = float(clean)
    except ValueError:
        return ""
    if has_k:
        val *= 1000.0
    if val <= 0:
        return ""
    return str(int(round(val)))


def _coerce_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        return val.strip().lower() in ("true", "1", "yes")
    return False


def _sanitize_llm_quote_field(key: str, val: Any) -> str:
    s = str(val or "").strip()
    if not s or s.lower() in ("n/a", "na", "none", "null", "unknown", "tbd", "pm", "unspecified", "-"):
        return ""
    if key in ("Driver_Included", "Fuel_Included"):
        low = s.lower()
        if low in ("yes", "true", "included", "with"):
            return "Yes"
        if low in ("no", "false", "excluded", "bare", "without"):
            return "No"
        return ""
    if key in ("Rate_PHP_Per_Month", "Rate_PHP_Per_Day", "Rate_PHP_Per_Trip", "Rate_PHP_Per_CBM"):
        if re.search(r"\b(?:cbm|bm|cubic|wheeler)\b", s, re.I):
            return ""
        has_k = bool(re.search(r"\d\s*k\b", s, re.I))
        num = _parse_php_number(s, has_k)
        if not num:
            return ""
        iv = int(num)
        bounds = {
            "Rate_PHP_Per_Month": (30000, 1500000),
            "Rate_PHP_Per_Day": (1500, 50000),
            "Rate_PHP_Per_Trip": (500, 80000),
            "Rate_PHP_Per_CBM": (50, 10000),
        }[key]
        return num if bounds[0] <= iv <= bounds[1] else ""
    if key == "Unit_Count":
        digits = re.sub(r"[^0-9]", "", s)
        return digits if digits and 1 <= int(digits) <= 200 else ""
    if key == "Truck_Capacity_CBM":
        m = re.search(r"\b(\d{1,2}(?:\s*[-–]\s*\d{1,2})?)\b", s)
        return m.group(1).replace(" ", "") if m else ""
    return s


def extract_quote_regex(text: str) -> dict[str, str]:
    """Deterministically extract PHP rental rates, capacity, inclusions, unit count, and phone."""
    raw = text or ""
    low = raw.lower()
    out = {
        "Truck_Capacity_CBM": "",
        "Truck_Type": "",
        "Unit_Count": "",
        "Rate_PHP_Per_Month": "",
        "Rate_PHP_Per_Day": "",
        "Rate_PHP_Per_Trip": "",
        "Rate_PHP_Per_CBM": "",
        "Driver_Included": "",
        "Fuel_Included": "",
        "Phone_Number": "",
    }

    # Capacity (e.g. 18 cbm / 18bm / 18 cubic / 18-20cbm)
    m_cap = re.search(r"\b(\d{1,2}(?:\s*[-–]\s*\d{1,2})?)\s*(?:cbm|bm|cu\.?\s*m|cubic(?:\s*meters?)?|m3)\b", low)
    if m_cap:
        out["Truck_Capacity_CBM"] = m_cap.group(1).replace(" ", "")

    # Brand + wheeler
    brand_m = re.search(r"\b(howo|shacman|sinotruk|faw|isuzu(?:\s+giga)?|hino|fuso|sino|dongfeng|jac)\b", low)
    wheel_m = re.search(r"\b(10\s*-?\s*wheeler|12\s*-?\s*wheeler|10w|12w)\b", low)
    parts = []
    if brand_m:
        parts.append(brand_m.group(1).upper() if len(brand_m.group(1)) <= 4 else brand_m.group(1).title())
    if wheel_m:
        w = wheel_m.group(1).upper().replace(" ", "").replace("-", "")
        w = "10W" if "10" in w else "12W"
        parts.append(w)
    if parts:
        out["Truck_Type"] = " ".join(parts)

    # Unit count (e.g., "6 units", "4 units available", "5 dump trucks")
    m_units = re.search(r"\b(\d{1,3})\s*(?:units?|trucks?|dump\s*trucks?)\b", low)
    if m_units:
        n = int(m_units.group(1))
        if 1 <= n <= 200:
            out["Unit_Count"] = str(n)

    # Monthly rate (e.g., 180k/month, 180k / month, 180000/month, P185,000 per month)
    m_mo = re.search(
        r"(?:php|₱|p)?\s*(\d{2,3}(?:,\d{3})+|\d{5,7}|\d{2,3}(?:\.\d+)?)\s*(k)?\s*(?:\s*/\s*|\s*per\s+|\s+)(?:mo(?:nth)?|monthly)\b",
        low,
    )
    if m_mo:
        val = _parse_php_number(m_mo.group(1), bool(m_mo.group(2)))
        if val and int(val) >= 30000:
            out["Rate_PHP_Per_Month"] = val

    # Daily rate (e.g., P8,500/day, P8,500 / day, 9k / day, 10000 per day)
    m_day = re.search(
        r"(?:php|₱|p)?\s*(\d{1,2}(?:,\d{3})+|\d{1,5}(?:\.\d+)?)\s*(k)?\s*(?:\s*/\s*|\s*per\s+|\s+)(?:day|daily|araw)\b",
        low,
    )
    if m_day:
        val = _parse_php_number(m_day.group(1), bool(m_day.group(2)))
        if val and 1500 <= int(val) <= 50000:
            out["Rate_PHP_Per_Day"] = val

    # Per-trip rate (e.g., ₱3,200 per trip, ₱3,200 / trip, 3500/trip, 4k/load)
    m_trip = re.search(
        r"(?:php|₱|p)?\s*(\d{1,2}(?:,\d{3})+|\d{1,5}(?:\.\d+)?)\s*(k)?\s*(?:\s*/\s*|\s*per\s+|\s+)(?:trip|biyahe|load)\b",
        low,
    )
    if m_trip:
        val = _parse_php_number(m_trip.group(1), bool(m_trip.group(2)))
        if val and 500 <= int(val) <= 80000:
            out["Rate_PHP_Per_Trip"] = val

    # Per-CBM rate (strictly requires "/" or "per" to NEVER confuse "18 cbm" capacity with price!)
    m_cbm = re.search(
        r"(?:php|₱|p)?\s*(\d{2,4}(?:,\d{3})?(?:\.\d+)?)\s*(?:\s*/\s*|\s+per\s+)(?:cbm|cu\.?\s*m|cubic)\b",
        low,
    )
    if m_cbm:
        val = _parse_php_number(m_cbm.group(1), False)
        if val and 50 <= int(val) <= 10000:
            out["Rate_PHP_Per_CBM"] = val

    # Driver & Fuel inclusions (supports standalone "bare", "w/ driver & diesel", Taglish variants)
    if re.search(r"\b(?:no\s+driver|without\s+driver|walang\s+driver|dry\s*lease|bare(?:\s*(?:unit|rental|truck|po))?)\b", low):
        out["Driver_Included"] = "No"
    elif re.search(r"\b(?:with\s+driver|kasama\s+(?:na\s+)?(?:ang\s+)?driver|w/\s*driver|wet\s*lease|operated)\b", low):
        out["Driver_Included"] = "Yes"

    if re.search(r"\b(?:no\s+(?:diesel|fuel)|without\s+(?:diesel|fuel)|walang\s+(?:diesel|krudo)|dry\s*lease|bare(?:\s*(?:unit|rental|truck|po))?|client\s*(?:shoulders?|provides?)\s*(?:diesel|fuel))\b", low):
        out["Fuel_Included"] = "No"
    elif re.search(
        r"(?:\bwith\b|\bw/|\bkasama(?:\s+na)?)\s+(?:(?:ang\s+)?driver\s*(?:and|&|/|at|,)\s*)?(?:diesel|fuel|krudo)\b|\b(?:wet\s*lease|all[\-\s]?in)\b",
        low,
    ):
        out["Fuel_Included"] = "Yes"

    # PH mobile number
    m_phone = re.search(r"(?:\+63|0)9\d{2}[\s\-]?\d{3}[\s\-]?\d{4}", raw)
    if m_phone:
        out["Phone_Number"] = m_phone.group(0).strip()

    return out


def extract_quote_from_text(
    text: str,
    *,
    backend: str = "qwen",
    use_llm: bool = True,
    env_path: Path | None = None,
) -> dict[str, str]:
    base = extract_quote_regex(text)
    if not use_llm or not (text or "").strip():
        return base

    prompt = (
        "Extract Philippine dump truck rental quote fields from this message as strict JSON ONLY.\n"
        "Keys: Truck_Capacity_CBM, Truck_Type, Unit_Count, Location, Rate_PHP_Per_Month, "
        "Rate_PHP_Per_Day, Rate_PHP_Per_Trip, Rate_PHP_Per_CBM, Driver_Included (Yes/No/''), "
        "Fuel_Included (Yes/No/''), Availability, Phone_Number.\n"
        "Rules: Use digits only for PHP rates (e.g. 180000 for 180k). Leave unknown keys as empty string ''. "
        "NEVER confuse truck capacity (e.g. 18 CBM) with a PHP rate.\n\n"
        f"MESSAGE:\n{text[:2500]}"
    )
    try:
        raw = call_llm_text(prompt, backend=backend, env_path=env_path)
        parsed = _parse_json_object(raw)
        for k in (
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
        ):
            val = _sanitize_llm_quote_field(k, parsed.get(k))
            if val and not base.get(k):
                base[k] = val
    except Exception:
        pass
    return base


def qualify_post(
    post: dict[str, Any],
    *,
    backend: str = "qwen",
    use_llm: bool = True,
    env_path: Path | None = None,
) -> dict[str, Any]:
    """Qualify a scraped Facebook Group post for 18 CBM dump truck rental availability."""
    text = str(post.get("post_text") or "")
    group_name = str(post.get("group_name") or "")
    author = str(post.get("author_name") or "")
    heur, reason = heuristic_screen_post(text, group_name=group_name)
    rx = extract_quote_regex(text)

    if heur is False:
        return {
            "qualified": False,
            "confidence": "high",
            "capacity_cbm": rx["Truck_Capacity_CBM"],
            "truck_type": rx["Truck_Type"],
            "unit_count": rx["Unit_Count"],
            "location": str(post.get("location") or ""),
            "reason": reason,
        }

    if heur is True and not use_llm:
        return {
            "qualified": True,
            "confidence": "high",
            "capacity_cbm": rx["Truck_Capacity_CBM"] or "18",
            "truck_type": rx["Truck_Type"],
            "unit_count": rx["Unit_Count"],
            "location": str(post.get("location") or ""),
            "reason": reason,
        }

    if not use_llm:
        return {
            "qualified": heur is True,
            "confidence": "medium" if heur is None else "high",
            "capacity_cbm": rx["Truck_Capacity_CBM"],
            "truck_type": rx["Truck_Type"],
            "unit_count": rx["Unit_Count"],
            "location": str(post.get("location") or ""),
            "reason": reason,
        }

    prompt = (
        "Decide if this Facebook Group post is a genuine OFFER of a 10-wheeler (or heavy-duty) standard DUMP TRUCK (NOT wing type / NOT wing van) "
        "FOR RENT in the Philippines with capacity >= 18 CBM (18, 20, 22, 24+ CBM — bigger than 18 CBM is even better, target budget <= PHP 15,000).\n"
        "IMPORTANT: If the post (or Facebook Business Page listing) offers a standard dump truck (e.g. 10W/12W HOWO, Shacman, FAW, Sinotruk, Isuzu Giga, Hino, or dump truck rental service) FOR RENT "
        "and does NOT specify a small capacity (< 18 CBM), set qualified=true with capacity_cbm='' so our agent can message them to confirm >= 18 CBM and <= PHP 15,000.\n"
        "Reject ONLY if: wing van / wing type / wingbody / closed van, someone is LOOKING FOR (LF) trucks to rent, selling trucks only (not renting), "
        "hiring drivers, selling parts, or explicitly small trucks (< 18 CBM, 4W/6W/mini-dump/elf/forward).\n"
        "Return strict JSON ONLY with keys: qualified (bool), confidence (high/medium/low), "
        "capacity_cbm (string e.g. '18', '20', or '' if unstated), truck_type (string e.g. 'HOWO 10W'), unit_count (string), location (string), reason (string).\n\n"
        f"GROUP: {group_name}\nAUTHOR: {author}\nPOST:\n{text[:2000]}"
    )
    try:
        raw = call_llm_text(prompt, backend=backend, env_path=env_path)
        parsed = _parse_json_object(raw)
        if "qualified" in parsed:
            q_flag = _coerce_bool(parsed.get("qualified"))
            cap = _sanitize_llm_quote_field("Truck_Capacity_CBM", parsed.get("capacity_cbm")) or rx["Truck_Capacity_CBM"] or ("18" if heur else "")
            truck_type = str(parsed.get("truck_type") or rx["Truck_Type"])
            llm_reason = str(parsed.get("reason") or reason)
            # Enforce NO wing type & >=18 CBM minimum strictly (never scan llm_reason which may say "not a wing van")
            if is_wing_type_text(f"{truck_type} {text}"):
                q_flag = False
                llm_reason = "wing-type / wing van excluded"
            if q_flag and cap:
                m_num = re.search(r"\d+", cap)
                if m_num and int(m_num.group(0)) < MIN_CAPACITY_CBM:
                    q_flag = False
                    llm_reason = f"capacity {cap} CBM below 18 CBM minimum"
            return {
                "qualified": q_flag,
                "confidence": str(parsed.get("confidence") or "medium"),
                "capacity_cbm": cap,
                "truck_type": truck_type,
                "unit_count": _sanitize_llm_quote_field("Unit_Count", parsed.get("unit_count")) or rx["Unit_Count"],
                "location": str(parsed.get("location") or post.get("location") or ""),
                "reason": llm_reason,
            }
    except Exception:
        pass

    return {
        "qualified": heur is True,
        "confidence": "medium" if heur is None else "high",
        "capacity_cbm": rx["Truck_Capacity_CBM"] or ("18" if heur else ""),
        "truck_type": rx["Truck_Type"],
        "unit_count": rx["Unit_Count"],
        "location": str(post.get("location") or ""),
        "reason": reason,
    }


def draft_initial_outreach(
    lead_row: dict[str, Any],
    *,
    mode: str = "both",
    variant_index: int = 0,
    backend: str = "qwen",
    use_llm: bool = False,
    template_path: Path | None = None,
    spec_path: Path | None = None,
    instructions_path: Path | None = None,
    recent_comments: list[str] | None = None,
    recent_dms: list[str] | None = None,
    env_path: Path | None = None,
) -> dict[str, str]:
    """Generate unique, non-repetitive Comment & Messenger DM guided by Obsidian `docs/Qwen Outreach Instructions.md`."""
    comment_text = ""
    dm_text = ""

    style_idx = (variant_index + random.randint(0, len(OUTREACH_STYLES) - 1)) % len(OUTREACH_STYLES)
    style_name, style_desc = OUTREACH_STYLES[style_idx]
    dm_style_name, dm_style_desc = OUTREACH_STYLES[(style_idx + 5) % len(OUTREACH_STYLES)]

    if use_llm:
        obsidian_brain = load_qwen_outreach_instructions(instructions_path)
        spec = load_rental_spec(spec_path)
        rules = "\n".join(f"- {r}" for r in load_approved_rules())
        lead_ctx = (
            f"OPERATOR NAME: {lead_row.get('Operator_Name') or 'Operator'}\n"
            f"GROUP / CHANNEL: {lead_row.get('Group_Name') or 'Facebook'}\n"
            f"TRUCK TYPE / BRAND: {lead_row.get('Truck_Type') or '10W Dump Truck'}\n"
            f"CAPACITY: {lead_row.get('Truck_Capacity_CBM') or '18+'} CBM\n"
            f"LOCATION: {lead_row.get('Location') or ''}\n"
            f"POST SNIPPET: {str(lead_row.get('Post_Snippet') or '')[:450]}"
        )

        def _gen_unique(channel: str, s_name: str, s_desc: str, recent_list: list[str] | None) -> str:
            avoid_block = "\n".join(f"- {m[:180]}" for m in (recent_list or [])[-8:]) or "(none yet)"
            if channel == "comment":
                task_note = (
                    "Write ONE brand-new short Facebook Group COMMENT (1-2 natural Pinoy sentences, 70-210 chars).\n"
                    "Mention that you sent a PM/DM on Messenger and reference a real detail from the post (name/truck/area) if available."
                )
                max_c = 280
            else:
                task_note = (
                    "Write ONE brand-new short, natural first cold Facebook Messenger DM (2-3 conversational sentences, 110-300 chars).\n"
                    "NO numbered checklist (1. 2. 3.), NO robotic copy-paste wording. DO NOT mention '15k' or a budget cap on the first cold DM "
                    "(ask naturally for availability + daily/monthly/per-trip PHP rate for a 10W >=18 CBM standard dump truck, not wing type — we negotiate <= 15k AFTER they reply)."
                )
                max_c = 500

            for attempt, temp in enumerate((0.85, 0.95)):
                retry_nudge = (
                    "\nCRITICAL RETRY: Your previous draft was too similar to a recently sent message. "
                    "Use a COMPLETELY different opening word, sentence order, and vocabulary!\n"
                    if attempt > 0
                    else ""
                )
                prompt = (
                    f"{task_note}\n"
                    f"ASSIGNED CONVERSATION STYLE ({s_name}): {s_desc}\n"
                    f"{retry_nudge}\n"
                    f"LEAD DETAILS:\n{lead_ctx}\n\n"
                    f"RENTAL SPEC:\n{spec}\n\n"
                    f"APPROVED RULES:\n{rules}\n\n"
                    f"RECENTLY SENT MESSAGES (DO NOT copy or reuse phrasing/openings from these):\n{avoid_block}\n\n"
                    "Return plain message text ONLY (no quotes, no markdown, no links, no phone numbers)."
                )
                try:
                    cand = call_llm_text(
                        prompt,
                        system=obsidian_brain,
                        backend=backend,
                        temperature=temp,
                        env_path=env_path,
                    ).strip().strip('"').strip("'")
                    ok = (
                        validate_outbound_comment(cand, max_chars=max_c)[0]
                        if channel == "comment"
                        else validate_outbound_reply(cand, max_chars=max_c)[0]
                    )
                    if not ok:
                        continue
                    too_sim, _ = is_too_similar_to_recent(cand, recent_list, threshold=0.55)
                    if not too_sim or attempt == 1:
                        return cand
                except Exception:
                    break
            return ""

        if mode in ("both", "comment"):
            comment_text = _gen_unique("comment", style_name, style_desc, recent_comments)
        if mode in ("both", "dm"):
            dm_text = _gen_unique("dm", dm_style_name, dm_style_desc, recent_dms)

    # Dynamic, non-repeating fallback when offline or if Qwen call failed
    if mode in ("both", "comment") and not comment_text:
        comment_text = _build_dynamic_fallback_outreach("comment", lead_row, variant_index, recent_comments)
    if mode in ("both", "dm") and not dm_text:
        dm_text = _build_dynamic_fallback_outreach("dm", lead_row, variant_index, recent_dms)

    if comment_text:
        ok_c, _ = validate_outbound_comment(comment_text)
        if not ok_c:
            comment_text = _FALLBACK_COMMENTS[variant_index % len(_FALLBACK_COMMENTS)]
    if dm_text:
        ok_d, _ = validate_outbound_reply(dm_text)
        if not ok_d:
            dm_text = _FALLBACK_DMS[variant_index % len(_FALLBACK_DMS)]

    return {"comment": comment_text, "dm": dm_text}


def _fallback_missing_fields_reply(missing_fields: list[str], *, negotiate_price: bool = False) -> str:
    ask_map = {
        "Rate": "rental rate po (target budget namin PHP 15,000 pababa)",
        "Truck_Capacity_CBM": "kung confirmed 18 CBM pataas (18/20/22 CBM) po at 10-wheeler standard dump truck (hindi wing type)",
        "Driver_Included": "kung kasama na po ang driver",
        "Fuel_Included": "kung kasama na po ang diesel/fuel (wet vs dry lease)",
        "Unit_Count": "ilang 10-wheeler 18 CBM+ units po ang available",
        "Location": "saan po current garage location ng units",
    }
    asked = [ask_map[f] for f in missing_fields if f in ask_map]
    if negotiate_price:
        extra = f" Pwede rin po pa-confirm {', '.join(asked[:3])}?" if asked else ""
        return (
            "Salamat po sa quote! Target budget po kasi ng boss namin ay PHP 15,000 pababa para sa 10-wheeler "
            "18 CBM+ standard dump truck (hindi wing type — mas okay kung mas malaki pa sa 18 CBM at <= 15k). "
            f"Kaya po ba ma-adjust sa PHP 15,000 or lower?{extra}"
        )
    if not asked:
        return (
            "Salamat po sa details! I-compile po namin ito para sa boss namin at mag-update po kami "
            "once finalized na ang deployment schedule."
        )
    joined = ", ".join(asked[:4])
    return f"Salamat po sa reply! Pwede po pa-confirm din {joined}? Para maisama po namin sa comparison ng boss namin. Salamat!"


def draft_messenger_reply(
    lead_row: dict[str, Any],
    messages: list[dict[str, str]],
    missing_fields: list[str],
    *,
    negotiate_price: bool = False,
    backend: str = "qwen",
    use_llm: bool = True,
    spec_path: Path | None = None,
    env_path: Path | None = None,
) -> dict[str, Any]:
    """Draft a validated Taglish Messenger reply asking for missing fields or negotiating <= PHP 15,000."""
    fallback = _fallback_missing_fields_reply(missing_fields, negotiate_price=negotiate_price)
    if not use_llm:
        return {"reply": fallback, "needs_human": False, "reason": "deterministic fallback"}

    spec = load_rental_spec(spec_path)
    obsidian_brain = load_qwen_outreach_instructions()
    rules = "\n".join(f"- {r}" for r in load_approved_rules())
    convo = "\n".join(f"{m.get('sender', 'them')}: {m.get('text', '')}" for m in messages[-8:])
    neg_note = (
        "PRICE NEGOTIATION REQUIRED: Operator's quote is above our PHP 15,000 target. Politely ask if they can "
        "adjust to PHP 15,000 or lower (especially for 10-wheeler >=18 CBM standard dump truck, not wing type)."
        if negotiate_price
        else ""
    )
    prompt = (
        "You are a polite Filipino procurement assistant sourcing 10-wheeler standard DUMP TRUCKS (NOT wing type) "
        "with capacity 18 CBM and above (bigger than 18 CBM is even better) at a target budget of PHP 15,000 or below via Facebook Messenger.\n"
        "Respond naturally in concise Taglish (max 450 chars). Never invent project location not in RENTAL SPEC. "
        "Never include URLs, WhatsApp links, or code fences.\n"
        f"{neg_note}\n"
        "Ask ONLY for the missing fields listed. If the operator asks a site/contract question not in RENTAL SPEC, "
        "politely say our project engineer/boss will confirm the exact site details once we compile available 18 CBM+ rates, and set needs_human=true.\n"
        'Return strict JSON ONLY: {"reply": "...", "needs_human": false, "reason": "..."}\n\n'
        f"RENTAL SPEC:\n{spec}\n\nAPPROVED RULES:\n{rules}\n\n"
        f"OPERATOR: {lead_row.get('Operator_Name', '')}\n"
        f"MISSING FIELDS: {', '.join(missing_fields) if missing_fields else 'None'}\n"
        f"RECENT MESSAGES:\n{convo}"
    )
    try:
        raw = call_llm_text(prompt, system=obsidian_brain, backend=backend, temperature=0.55, env_path=env_path)
        parsed = _parse_json_object(raw)
        candidate = str(parsed.get("reply") or "").strip()
        needs_human = _coerce_bool(parsed.get("needs_human", False))
        reason = str(parsed.get("reason") or "")
        ok, err = validate_outbound_reply(candidate, max_chars=650)
        if ok:
            return {"reply": candidate, "needs_human": needs_human, "reason": reason}
        return {"reply": fallback, "needs_human": True, "reason": f"LLM reply failed safety check: {err}"}
    except Exception as exc:
        return {"reply": fallback, "needs_human": False, "reason": f"LLM fallback: {exc}"}
