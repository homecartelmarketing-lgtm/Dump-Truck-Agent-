"""Facebook safety guardrails, 18 CBM post screening, URL validation, and playbook I/O."""
from __future__ import annotations

import re
import urllib.parse
from pathlib import Path
from typing import Any

import dumptruck_paths
from dumptruck_state import is_cooldown_active

BASE_DIR = dumptruck_paths.get_app_dir()
DEFAULT_PLAYBOOK = BASE_DIR / "docs" / "learned_playbook.md"
MAX_REPLY_CHARS = 900
MAX_COMMENT_CHARS = 420

_CHECKPOINT_URL_CUES = (
    "/checkpoint",
    "/login/identify",
    "/recover/",
    "/account_status",
    "/disabled",
    "/help/contact/",
    "checkpoint_src=",
)

_CHECKPOINT_TEXT_CUES = (
    "you're temporarily blocked",
    "you’re temporarily blocked",
    "temporarily blocked from using this feature",
    "we suspended your account",
    "your account has been locked",
    "confirm your identity",
    "help us confirm it's you",
    "enter the security code",
    "complete a security check",
    "we noticed unusual activity",
    "you can't use this feature right now",
)

_LOGIN_URL_CUES = (
    "/login",
    "/login.php",
    "login_attempt=",
)

_LOGIN_TEXT_CUES = (
    "log in to facebook",
    "email address or phone number",
    "create new account",
    "forgotten password",
    "forgot password",
)

_CBM_18_RE = re.compile(
    r"\b(?:(?:1[89]|2[0-9]|3[0-5])\s*(?:cbm|bm|cu\.?\s*m|cubic(?:\s*meters?)?|m3)|"
    r"(?:1[89]|2[0-4])\s*[-–to]+\s*(?:2[0-9]|3[0-5])\s*(?:cbm|bm))\b",
    re.I,
)
_SMALL_CBM_RE = re.compile(
    r"\b(?:[2-9]|1[0-7])\s*(?:cbm|bm|cu\.?\s*m|cubic)\b|\b(?:mini\s*dump|elf\s*dump|4\s*-?\s*wheeler|6\s*-?\s*wheeler|forward\s*dump)\b",
    re.I,
)
_WING_TYPE_RE = re.compile(
    r"\b(?:wing\s*van|wingvan|wing[\-\s]?type|wingtype|wing[\-\s]?body|wingbody|gull[\-\s]?wing|side[\-\s]?opening\s*wing|closed\s*van|aluminum\s*van)\b",
    re.I,
)
_DUMP_TRUCK_RE = re.compile(
    r"\b(?:dump\s*truck|dumptruck|tipper|howo|shacman|sinotruk|faw|10\s*-?\s*wheeler|12\s*-?\s*wheeler|10w|12w|hauling\s*truck)\b",
    re.I,
)
_RENTAL_OFFER_RE = re.compile(
    r"\b(?:for\s*rent|rental|pa[\-\s]+rent|papa[\-\s]?rent|(?:pa[\-\s]?)?arkila|for\s+hire|"
    r"available\s+(?:for\s+)?(?:rent|hauling|lease|deployment)|"
    r"open\s+for\s+(?:rent|hauling|lease)|ready\s+to\s+deploy|dry\s*lease|wet\s*lease|"
    r"monthly\s*rate|daily\s*rate|per\s*trip|per\s*cbm\s*hauling)\b",
    re.I,
)
_NOT_FOR_RENT_RE = re.compile(r"\b(?:not\s+for\s*rent|hindi\s+for\s*rent|for\s+sale\s+only)\b", re.I)
_NON_DUMP_EQUIPMENT_RE = re.compile(
    r"\b(?:concrete\s*mixer|transit\s*mixer|fuel\s*tanker|water\s*tanker|septic\s*tank|vacuum\s*truck|wing\s*van)\b",
    re.I,
)
_LOOKING_FOR_RE = re.compile(
    r"(?:^|\n|\s)(?:lf(?:\s*[:\-]|\s+(?:for\b|ng\b|units?\b|\d|dump|18|10w|12w))|"
    r"looking\s+for\s+(?!direct\s+project|project|contract|hauling\s+contract|site|client|subcon)(?:18|10w|12w|\d|a\s+|an\s+|dump|unit|truck)|"
    r"naghahanap\s+(?:po\s+)?(?:ng\s+)?(?:18|dump|truck|unit)|"
    r"hanap\s+(?:po\s+)?(?:ng|kami)\s+(?:18|dump|truck|unit)|"
    r"in\s+need\s+of\s+(?:\d+\s*)?(?:18|dump|truck|unit)|"
    r"urgently\s+need(?:ing|ed)?\s+(?:\d+\s*)?(?:18|dump|truck|unit)|"
    r"(?<!no\s)(?<!you\s)\bneed\s+(?:ng\s+)?(?:\d+\s*(?:units?|cbm|bm|dump|truck)|18\s*(?:cbm|bm)|dump\s*truck))",
    re.I,
)
_SALE_ONLY_RE = re.compile(
    r"\b(?:for\s*sale|selling|benta|binebenta|for\s*assume|assume\s*balance|cash\s+or\s+financing|"
    r"low\s+down\s*payment|down\s*payment|in[\-\s]?house\s+financing|bank\s+financing|"
    r"flexible\s+financing|monthly\s+amortization|brand\s+new\s+unit|released\s+through\s+financing|dp\s+only)\b",
    re.I,
)
_NON_RENTAL_NOISE_RE = re.compile(
    r"\b(?:urgent\s*hiring|hiring\s*[:\-]?\s*.*driver|driver\s*wanted|looking\s+for\s+driver|"
    r"spare\s*parts|tires?\s+for\s+sale|rc\s+dump\s+truck|diecast|toy\s+truck|scale\s+model)\b",
    re.I,
)

_EXTERNAL_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
_OFFPLATFORM_REDIRECT_RE = re.compile(
    r"\b(?:wa\.me/|t\.me/|whatsapp\s+me\s+at|add\s+me\s+on\s+(?:whatsapp|telegram|wechat|viber))\b",
    re.I,
)

_AI_BOT_CUES = (
    "thanks for messaging us",
    "we try to be as responsive as possible",
    "we received your message and appreciate",
    "this is an automated reply",
    "automatic reply",
    "away right now",
    "we'll get back to you soon",
)

_ACK_ONLY_RE = re.compile(
    r"^(?:ok(?:ay)?|noted|cge|sige|ge|copy|copy\s+po|got\s+it|thanks|thank\s+you|ty|salamat|"
    r"wait\s+lang|check\s+ko|checking|sure|po|noted\s+po|ok\s+po|sige\s+po|wait\s+po)"
    r"(?:\s+(?:po|sir|ma'?am|boss|noted|thanks|salamat|wait|lang|check|ko)){0,4}[\s.!?,]*$",
    re.I,
)

_PRICE_SIGNAL_RE = re.compile(
    r"(?:php|₱|p\s*\d|(?:\b\d{2,3}\s*k\b)|\b\d{1,3},\d{3}\b|per\s*(?:day|month|trip|cbm|load)|/\s*(?:day|mo|month|trip|cbm))",
    re.I,
)

_MEDIA_EXTS = (".pdf", ".xlsx", ".xls", ".csv", ".doc", ".docx", ".png", ".jpg", ".jpeg", ".webp")
_ATTACHMENT_TEXT_CUE_RE = re.compile(
    r"\b(?:attached|attachment|see\s+(?:the\s+)?(?:pdf|excel|file|rate\s*card|quotation|photo|pic)|"
    r"sent\s+(?:you\s+)?(?:the\s+)?(?:pdf|excel|rate\s*card|quotation)\s*(?:file)?)\b",
    re.I,
)

_OP_STOPWORDS = {
    "trucking", "hauling", "services", "service", "rental", "rentals", "corp", "corporation",
    "inc", "co", "ltd", "enterprises", "enterprise", "construction", "heavy", "equipment",
    "dump", "truck", "trucks", "philippines", "ph", "the", "and", "of",
}


def is_allowed_facebook_url(url: str) -> bool:
    """Strictly allow HTTPS facebook.com URLs only (blocks messenger.com direct nav & external URLs)."""
    if not url or not isinstance(url, str):
        return False
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    return host == "facebook.com" or host.endswith(".facebook.com")


def normalize_fb_group_url(url: str) -> tuple[str, str]:
    """Return `(group_id_or_slug, canonical_group_url)` for a Facebook group URL, or `('', '')`."""
    if not url:
        return "", ""
    raw = url.strip()
    if raw.startswith("http://"):
        raw = "https://" + raw[7:]
    if not is_allowed_facebook_url(raw):
        return "", ""
    parsed = urllib.parse.urlparse(raw)
    parts = [p for p in (parsed.path or "").split("/") if p]
    if len(parts) < 2 or parts[0].lower() != "groups":
        return "", ""
    slug = parts[1].strip()
    if not slug or slug.lower() in ("feed", "discover", "joins", "search", "create", "notifications"):
        return "", ""
    return slug, f"https://www.facebook.com/groups/{slug}/"


def normalize_fb_post_url(url: str) -> str:
    """Strip tracking params and normalize host to `https://www.facebook.com` for reliable dedupe."""
    if not url:
        return ""
    raw = url.strip()
    if raw.startswith("http://"):
        raw = "https://" + raw[7:]
    if not is_allowed_facebook_url(raw):
        return ""
    parsed = urllib.parse.urlparse(raw)
    path = (parsed.path or "").rstrip("/")
    if not path:
        return ""
    qs = urllib.parse.parse_qs(parsed.query)
    keep_keys = [k for k in ("story_fbid", "id", "multi_permalinks") if k in qs]
    clean_query = urllib.parse.urlencode([(k, qs[k][0]) for k in keep_keys]) if keep_keys else ""
    base = f"https://www.facebook.com{path}"
    return f"{base}?{clean_query}" if clean_query else base


def extract_messenger_thread_id(url: str) -> str:
    """Extract numeric thread ID from `facebook.com/messages/t/<id>` or `/messages/e2ee/t/<id>`."""
    if not url:
        return ""
    m = re.search(r"/messages/(?:e2ee/)?t/(\d+)", str(url))
    return m.group(1) if m else ""


def is_facebook_checkpoint_url(url: str, page_text: str = "") -> bool:
    u = (url or "").lower()
    if any(cue in u for cue in _CHECKPOINT_URL_CUES):
        return True
    txt = (page_text or "").lower()
    return any(cue in txt for cue in _CHECKPOINT_TEXT_CUES)


def is_facebook_login_url(url: str, page_text: str = "") -> bool:
    u = (url or "").lower()
    if any(cue in u for cue in _LOGIN_URL_CUES):
        return True
    txt = (page_text or "").lower()
    hits = sum(1 for cue in _LOGIN_TEXT_CUES if cue in txt)
    return hits >= 2


def is_automation_paused(base_dir: Path = BASE_DIR, state: dict[str, Any] | None = None) -> tuple[bool, str]:
    pause_file = Path(base_dir) / "data" / "PAUSE_AUTOMATION"
    if pause_file.exists():
        return True, f"PAUSE_AUTOMATION file present ({pause_file})"
    if state:
        cd_active, cd_reason = is_cooldown_active(state)
        if cd_active:
            return True, f"cooldown active: {cd_reason}"
    return False, ""


_GROUP_INCLUDE_RE = re.compile(
    r"\b(?:dump\s*truck|dumptruck|heavy\s*equipment|hauling|quarry|earthwork|aggregates|"
    r"howo|shacman|10\s*-?\s*wheeler|12\s*-?\s*wheeler|10w|12w|tipper|trucking\s+rental|truck\s+rent(?:ing|al)?)\b",
    re.I,
)
_GROUP_EXCLUDE_RE = re.compile(
    r"(?:\b(?:lipat[\-\s]?bahay|spare\s*parts|all\s+parts|engine\s+parts|truckspotters?|driver(?:s)?\s*(?:&|and)?\s*helper|"
    r"driver\s+hiring|job\s+hiring|urgent\s+hiring|dropside|backload|cargo\s+truck|"
    r"samahan\s+ng\b.*\bdriver|dumptruck\s+driver|dump\s*truck\s+driver|truck\s+driver(?:s)?\b|"
    r"surplus|bentahan|junk\s*shop|disposal|buy\s*(?:n|&|and)\s*sell|trucks?\s+for\s+sale|"
    r"elf\s+truck|mini\s*dump(?:truck)?|for\s+sale\s+philippines)\b|"
    r"\bfor\s+sale\s*\(philippines\)|\bfor\s+sale\s*!?\s*$)",
    re.I,
)
_GROUP_BOOM_ONLY_RE = re.compile(r"\b(?:boom\s*truck|mobile\s*crane|lowbed|flatbed|self[\-\s]?loading)\b", re.I)


def is_relevant_dumptruck_group(group_name: str, group_url: str = "") -> tuple[bool, str]:
    """Filter discovered/joined FB groups so personal, anime, job-hiring, wing-van, lipat-bahay & mini-dump groups are skipped."""
    blob = f"{group_name or ''} {group_url or ''}".strip()
    if not blob:
        return False, "empty group name"
    if is_wing_type_text(blob):
        return False, "wing-van / closed-van group excluded"
    has_big_wheeler = bool(re.search(r"\b(?:10\s*-?\s*wheeler|12\s*-?\s*wheeler|10w|12w|18\s*(?:cbm|bm))\b", blob, re.I))
    if re.search(r"\b(?:mini\s*dump(?:truck)?|elf\s+truck|driver(?:s)?\s+(?:of|helper|&))\b", blob, re.I) and not has_big_wheeler:
        return False, "mini-dump/elf/driver-only group excluded"
    has_dump = bool(re.search(r"\b(?:dump\s*truck|dumptruck|10\s*-?\s*wheeler|10w)\b", blob, re.I))
    has_heavy = bool(re.search(r"\bheavy\s*equipment\b", blob, re.I))
    if not _GROUP_INCLUDE_RE.search(blob):
        return False, "non-trucking/personal group excluded"
    if _GROUP_EXCLUDE_RE.search(blob):
        # Never allow dropside/parts/for-sale-only/buy-n-sell groups even if "10 wheeler" appears in name
        hard_exclude = bool(re.search(r"\b(?:dropside|all\s+parts|spare\s*parts|engine\s+parts|trucks?\s+for\s+sale|buy\s*(?:n|&|and)\s*sell|samahan\s+ng\b.*\bdriver|dumptruck\s+driver|dump\s*truck\s+driver)\b", blob, re.I))
        if hard_exclude or not (has_dump and re.search(r"\b(?:rent|rental|hauling|project)\b", blob, re.I)):
            return False, "non-rental/lipat-bahay/mini-dump/driver-hiring/sale-only group excluded"
    if _GROUP_BOOM_ONLY_RE.search(blob) and not (has_dump or has_heavy):
        return False, "boom/crane-only group excluded"
    return True, "relevant dump truck / heavy equipment group"


_NEGATED_WING_RE = re.compile(
    r"\b(?:not(?:\s+a)?|no|hindi|non[\-\s]?)\s*(?:wing\s*van|wingvan|wing[\-\s]?type|wingtype|wing[\-\s]?body|wingbody|closed\s*van)\b",
    re.I,
)


def is_looking_for_dumptruck_post(text: str, group_name: str = "") -> bool:
    """True when a post is a genuine 'LF / Looking For' dump-truck rental request (useful for mining owner comments)."""
    body = (text or "").strip()
    if not body or is_wing_type_text(body):
        return False
    if not _LOOKING_FOR_RE.search(body):
        return False
    has_truck = bool(_DUMP_TRUCK_RE.search(body)) or ("dump" in (group_name or "").lower())
    return has_truck


def is_wing_type_text(text: str) -> bool:
    """True if text describes a wing van / wing-type / closed van truck (ignores negated 'not wing type' / 'hindi wing')."""
    cleaned = _NEGATED_WING_RE.sub(" ", text or "")
    return bool(_WING_TYPE_RE.search(cleaned))


def heuristic_screen_post(text: str, group_name: str = "") -> tuple[bool | None, str]:
    """Deterministic pre-screen for Facebook Group posts offering >=18 CBM 10W standard dump trucks FOR RENT.

    Returns:
      (True, reason)  -> strong >=18 CBM standard dump truck rental offer (not wing type)
      (False, reason) -> clear reject (wing type/van, <18 CBM, LF/looking for, for sale only, job/parts)
      (None, reason)  -> plausible dump truck rental without explicit CBM; send to LLM
    """
    body = (text or "").strip()
    if not body or len(body) < 12:
        return False, "empty or too-short post"

    if is_wing_type_text(body):
        return False, "wing-type / closed van excluded (standard dump truck only)"

    if _NON_RENTAL_NOISE_RE.search(body):
        return False, "non-rental noise (hiring/parts/toy)"

    if _NOT_FOR_RENT_RE.search(body):
        return False, "explicitly not for rent / for sale only"

    has_rent = bool(_RENTAL_OFFER_RE.search(body))

    if _LOOKING_FOR_RE.search(body):
        # Supplier ads often use rhetorical hooks like "FOR RENT! Naghahanap ng dump truck? Mura at ready to work!"
        rhetorical_supplier = has_rent and bool(
            re.search(r"naghahanap\s+(?:ba\s+)?(?:kayo\s+)?(?:ng\s+)?[^.\n]{0,80}\?", body, re.I)
        )
        if not rhetorical_supplier:
            return False, "looking for / renter post (not offering trucks)"

    has_18_plus = bool(_CBM_18_RE.search(body))
    has_small = bool(_SMALL_CBM_RE.search(body))
    has_non_dump = bool(_NON_DUMP_EQUIPMENT_RE.search(body))
    has_truck = bool(_DUMP_TRUCK_RE.search(body)) or ("dump truck" in (group_name or "").lower())
    has_sale = bool(_SALE_ONLY_RE.search(body))

    if has_non_dump and not bool(_DUMP_TRUCK_RE.search(body)):
        return False, "non-dump-truck heavy equipment (mixer/tanker)"

    if has_sale and not has_rent:
        return False, "for sale only (no rental offer)"

    if has_small and not has_18_plus:
        return False, "small truck capacity (<18 CBM excluded)"

    if has_18_plus and has_rent and has_truck:
        return True, "explicit >=18 CBM dump truck for rent"

    if has_18_plus and has_rent:
        return None, ">=18 CBM rental offer without explicit dump truck keyword — check via LLM"

    if has_truck and has_rent:
        return None, "dump truck for rent without explicit >=18 CBM — verify via LLM or inquiry"

    if has_18_plus and has_truck and not has_sale:
        return None, ">=18 CBM dump truck mention without explicit rental keyword — check via LLM"

    return False, "not a >=18 CBM dump truck rental offer"


def validate_outbound_reply(text: str, *, max_chars: int = MAX_REPLY_CHARS) -> tuple[bool, str]:
    txt = (text or "").strip()
    if not txt:
        return False, "empty reply"
    if len(txt) > max_chars:
        return False, f"reply exceeds max length ({len(txt)} > {max_chars})"
    if "```" in txt or "<tool_call>" in txt.lower():
        return False, "malformed markdown/tool artifact in reply"
    if _OFFPLATFORM_REDIRECT_RE.search(txt):
        return False, "blocked off-platform redirect link/phrase"

    for match in _EXTERNAL_URL_RE.finditer(txt):
        raw_url = match.group(0).rstrip(".,);")
        if not is_allowed_facebook_url(raw_url):
            return False, f"blocked non-Facebook external URL ({raw_url})"

    return True, ""


def validate_outbound_comment(text: str, *, max_chars: int = MAX_COMMENT_CHARS) -> tuple[bool, str]:
    return validate_outbound_reply(text, max_chars=max_chars)


def is_ai_bot_message(text: str) -> bool:
    low = (text or "").lower()
    return any(cue in low for cue in _AI_BOT_CUES)


def is_ack_only(text: str) -> bool:
    txt = (text or "").strip()
    if not txt or len(txt) > 90:
        return False
    if _PRICE_SIGNAL_RE.search(txt) or "?" in txt:
        return False
    return bool(_ACK_ONLY_RE.match(txt))


def has_media_attachment(attachments: list[dict[str, Any]] | None, text: str = "") -> bool:
    for item in attachments or []:
        name = str(item.get("name") or item.get("url") or "").lower()
        typ = str(item.get("type") or "").lower()
        if typ in ("file", "pdf", "excel", "document", "image"):
            return True
        if any(ext in name for ext in _MEDIA_EXTS):
            return True
    if text and _ATTACHMENT_TEXT_CUE_RE.search(text):
        return True
    return False


def _operator_tokens(name: str) -> set[str]:
    raw = re.sub(r"[^0-9a-z ]", " ", (name or "").lower())
    toks = {t for t in raw.split() if len(t) > 1}
    distinct = toks - _OP_STOPWORDS
    return distinct or toks


def is_duplicate_operator(a: str, b: str) -> bool:
    """True when two names refer to the same operator; blocks single-token personal-name collisions."""
    na, nb = (a or "").strip(), (b or "").strip()
    if not na or not nb:
        return False
    if na.lower() == nb.lower():
        return True
    ta, tb = _operator_tokens(na), _operator_tokens(nb)
    overlap = ta & tb
    if not overlap:
        return False
    # Require >=2 overlapping non-stopword tokens so "Juan" never collides with "Juan Hauling"
    if len(overlap) < 2:
        return False
    union = ta | tb
    return (len(overlap) / len(union)) >= 0.65 or ta == tb


def load_approved_rules(playbook_path: Path = DEFAULT_PLAYBOOK) -> list[str]:
    pb = Path(playbook_path)
    if not pb.exists():
        return []
    lines = pb.read_text(encoding="utf-8").splitlines()
    in_approved = False
    rules: list[str] = []
    for raw in lines:
        s = raw.strip()
        if s.startswith("### "):
            in_approved = s[4:].strip().lower() == "approved rules"
            continue
        if in_approved and s.startswith("- "):
            rule = s[2:].strip()
            if rule and not rule.startswith("("):
                rules.append(rule)
    return rules


def append_pending_proposal(
    title: str,
    rules: list[str],
    evidence: str,
    playbook_path: Path = DEFAULT_PLAYBOOK,
) -> None:
    pb = Path(playbook_path)
    pb.parent.mkdir(parents=True, exist_ok=True)
    if not pb.exists():
        pb.write_text(
            "# Dump Truck Agent Learned Playbook\n\n### Approved Rules\n\n### Pending Human Review\n",
            encoding="utf-8",
        )
    existing = pb.read_text(encoding="utf-8")
    if "### Pending Human Review" not in existing:
        existing = existing.rstrip() + "\n\n### Pending Human Review\n"

    bullet_block = "\n".join(f"- {r.strip()}" for r in rules if r.strip())
    entry = f"\n#### {title}\n{bullet_block}\n- _Evidence:_ {evidence.strip()}\n"
    pb.write_text(existing.rstrip() + "\n" + entry, encoding="utf-8")
