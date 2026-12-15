"""Persistent JSON state store for Dump Truck Agent Facebook automation."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

import dumptruck_paths

BASE_DIR = dumptruck_paths.get_app_dir()
DEFAULT_STATE_FILE = BASE_DIR / "data" / "dumptruck_state.json"
PROTECTED_COOLDOWN_REASONS = ("facebook_checkpoint", "facebook_account_restricted")


def _default_state() -> dict[str, Any]:
    return {
        "last_hash": {},
        "reply_counts_by_day": {},
        "engage_counts_by_day": {},
        "followup_sent": {},
        "negotiate_sent": {},
        "thread_to_lead": {},
        "claimed_posts": {},
        "needs_human": [],
        "transcripts": [],
        "recent_comments": [],
        "recent_dms": [],
        "keyword_index": 0,
        "group_scan_index": 0,
        "variant_index": 0,
        "pause_until": 0.0,
        "pause_reason": "",
    }


def load_state(state_path: Path = DEFAULT_STATE_FILE) -> dict[str, Any]:
    state_path = Path(state_path)
    base = _default_state()
    if not state_path.exists():
        return base
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("State JSON root must be an object")
        cleaned: dict[str, Any] = {}
        for k, default_val in base.items():
            val = raw.get(k, default_val)
            if isinstance(default_val, dict):
                cleaned[k] = val if isinstance(val, dict) else dict(default_val)
            elif isinstance(default_val, list):
                cleaned[k] = val if isinstance(val, list) else list(default_val)
            elif isinstance(default_val, float):
                try:
                    cleaned[k] = float(val) if val is not None else default_val
                except (TypeError, ValueError):
                    cleaned[k] = default_val
            elif isinstance(default_val, int):
                try:
                    cleaned[k] = int(val) if val is not None and not isinstance(val, bool) else default_val
                except (TypeError, ValueError):
                    cleaned[k] = default_val
            elif isinstance(default_val, str):
                cleaned[k] = val if isinstance(val, str) else default_val
            else:
                cleaned[k] = val
        for k, v in raw.items():
            if k not in cleaned:
                cleaned[k] = v
        return cleaned
    except Exception:
        backup = state_path.with_suffix(state_path.suffix + ".corrupt")
        try:
            shutil.copy2(state_path, backup)
        except Exception:
            pass
        return base


def save_state(state: dict[str, Any], state_path: Path = DEFAULT_STATE_FILE) -> None:
    state_path = Path(state_path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=state_path.stem + ".", suffix=".tmp", dir=str(state_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
        last_err: OSError | None = None
        for attempt in range(8):
            try:
                os.replace(tmp_name, state_path)
                last_err = None
                break
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.08 * (attempt + 1))
        if last_err is not None:
            raise last_err
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def is_protected_cooldown_active(state: dict[str, Any], now: float | None = None) -> tuple[bool, str]:
    active, msg = is_cooldown_active(state, now=now)
    if active and str(state.get("pause_reason") or "") in PROTECTED_COOLDOWN_REASONS:
        return True, msg
    return False, ""


def set_cooldown(state: dict[str, Any], minutes: int = 60, reason: str = "") -> None:
    state["pause_until"] = time.time() + max(1, minutes) * 60
    state["pause_reason"] = reason or "cooldown"


def is_cooldown_active(state: dict[str, Any], now: float | None = None) -> tuple[bool, str]:
    until = float(state.get("pause_until") or 0.0)
    cur = time.time() if now is None else now
    if until > cur:
        mins_left = max(1, int((until - cur) / 60) + 1)
        reason = str(state.get("pause_reason") or "cooldown")
        return True, f"{reason} ({mins_left}m remaining)"
    return False, ""


def clear_cooldown_safe(state: dict[str, Any], *, force: bool = False) -> tuple[bool, str]:
    """Clear cooldown unless a 24h Facebook checkpoint/restriction lock is active (requires force=True)."""
    reason = str(state.get("pause_reason") or "")
    if reason in PROTECTED_COOLDOWN_REASONS and not force:
        return (
            False,
            f"Refused to clear {reason} lock automatically. "
            "Resolve the Facebook checkpoint or restriction manually in Chrome :9227 first, then pass force=True.",
        )
    state["pause_until"] = 0.0
    state["pause_reason"] = ""
    return True, f"Cleared cooldown ({reason or 'none'})."


def is_post_claimed(state: dict[str, Any], post_key: str, channel: str) -> bool:
    claimed = state.get("claimed_posts") or {}
    channels = claimed.get(post_key) or {}
    return bool(channels.get(channel))


def claim_post_engagement(state: dict[str, Any], post_key: str, channel: str) -> bool:
    """Atomically mark `(post_key, channel)` as claimed in state BEFORE sending. Returns False if already claimed."""
    claimed = state.setdefault("claimed_posts", {})
    channels = claimed.setdefault(post_key, {})
    if channels.get(channel):
        return False
    channels[channel] = time.strftime("%Y-%m-%d %H:%M:%S")
    return True


def daily_reply_count(state: dict[str, Any], thread_id: str, day: str) -> int:
    by_day = state.setdefault("reply_counts_by_day", {})
    return int(by_day.get(day, {}).get(str(thread_id), 0))


def record_reply_sent(state: dict[str, Any], thread_id: str, day: str) -> int:
    by_day = state.setdefault("reply_counts_by_day", {})
    day_map = by_day.setdefault(day, {})
    key = str(thread_id)
    day_map[key] = int(day_map.get(key, 0)) + 1
    return day_map[key]


def daily_engage_count(state: dict[str, Any], day: str) -> int:
    by_day = state.setdefault("engage_counts_by_day", {})
    return int(by_day.get(day, 0))


def record_engage_sent(state: dict[str, Any], day: str) -> int:
    by_day = state.setdefault("engage_counts_by_day", {})
    by_day[day] = int(by_day.get(day, 0)) + 1
    return by_day[day]


def append_transcript(state: dict[str, Any], entry: dict[str, Any], max_items: int = 50) -> None:
    items = state.setdefault("transcripts", [])
    items.append(entry)
    if len(items) > max_items:
        del items[:-max_items]


def flag_needs_human(state: dict[str, Any], item: dict[str, Any], max_items: int = 100) -> None:
    items = state.setdefault("needs_human", [])
    items.append(item)
    if len(items) > max_items:
        del items[:-max_items]


def record_recent_outreach(state: dict[str, Any], channel: str, text: str, max_items: int = 30) -> None:
    """Remember the last N sent comments or DMs so Qwen never repeats or clones recent messages."""
    clean = (text or "").strip()
    if not clean:
        return
    key = "recent_comments" if channel == "comment" else "recent_dms"
    items = state.setdefault(key, [])
    items.append(clean)
    if len(items) > max_items:
        del items[:-max_items]
