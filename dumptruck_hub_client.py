"""Pure-stdlib offline-first sync & error telemetry client for DumpTruckAgent.exe workers."""
from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import dumptruck_paths


def _parse_dotenv_simple(env_path: Path) -> dict[str, str]:
    vals: dict[str, str] = {}
    if not env_path.exists():
        return vals
    try:
        for raw in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k, v = k.strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                v = v[1:-1]
            if k:
                vals[k] = v
    except OSError:
        pass
    return vals


def resolve_hub_config(base_dir: Path | None = None) -> tuple[str, str, str]:
    """Return `(hub_url, hub_token, worker_name)` from env vars or `.env`."""
    root = Path(base_dir) if base_dir else dumptruck_paths.get_app_dir()
    dotenv = _parse_dotenv_simple(root / ".env")

    def _get(key: str, default: str = "") -> str:
        return (os.environ.get(key) or dotenv.get(key) or default).strip()

    url = _get("DUMPTRUCK_HUB_URL").rstrip("/")
    token = _get("DUMPTRUCK_HUB_TOKEN")
    worker = _get("DUMPTRUCK_WORKER_NAME") or socket.gethostname() or "PC-Worker"
    return url, token, worker


def is_hub_configured(base_dir: Path | None = None) -> bool:
    url, token, _ = resolve_hub_config(base_dir)
    return bool(url and token)


def _request_json(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    base_dir: Path | None = None,
    timeout: float = 6.0,
) -> dict[str, Any] | None:
    url, token, _ = resolve_hub_config(base_dir)
    if not url or not token:
        return None
    full_url = f"{url}{path}"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(full_url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw else {}
            return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return None


def push_heartbeat(
    *,
    phase: str = "idle",
    cdp_online: bool = False,
    paused: bool = False,
    engaged_today: int = 0,
    daily_cap: int = 20,
    leads_total: int = 0,
    groups_total: int = 0,
    last_error: str = "",
    last_log_tail: str = "",
    clear_error: bool = False,
    base_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Send live PC health heartbeat to Railway Hub and return remote control directives (e.g. remote_pause)."""
    url, token, worker = resolve_hub_config(base_dir)
    if not url or not token:
        return None
    return _request_json(
        "POST",
        "/api/sync/heartbeat",
        {
            "worker_name": worker,
            "host": socket.gethostname(),
            "status": "online",
            "phase": phase,
            "cdp_online": bool(cdp_online),
            "paused": bool(paused),
            "engaged_today": int(engaged_today),
            "daily_cap": int(daily_cap),
            "leads_total": int(leads_total),
            "groups_total": int(groups_total),
            "last_error": last_error,
            "last_log_tail": last_log_tail[-4000:],
            "clear_error": bool(clear_error),
            "app_version": "exe-v2",
        },
        base_dir=base_dir,
    )


def push_leads(leads: list[dict[str, Any]], *, base_dir: Path | None = None) -> dict[str, Any] | None:
    if not leads:
        return None
    _, _, worker = resolve_hub_config(base_dir)
    return _request_json(
        "POST",
        "/api/sync/leads",
        {"worker_name": worker, "leads": leads},
        base_dir=base_dir,
        timeout=10.0,
    )


def pull_leads(*, base_dir: Path | None = None) -> list[dict[str, Any]]:
    res = _request_json("GET", "/api/sync/leads", None, base_dir=base_dir, timeout=10.0)
    if isinstance(res, dict) and isinstance(res.get("leads"), list):
        return res["leads"]
    return []


def push_groups(groups: list[dict[str, Any]], *, base_dir: Path | None = None) -> dict[str, Any] | None:
    if not groups:
        return None
    _, _, worker = resolve_hub_config(base_dir)
    return _request_json(
        "POST",
        "/api/sync/groups",
        {"worker_name": worker, "groups": groups},
        base_dir=base_dir,
        timeout=10.0,
    )


def claim_lead(lead: dict[str, Any], *, base_dir: Path | None = None) -> tuple[bool, str]:
    """Ask Railway Hub if this worker may DM/comment on a lead; fail-open if Hub is unconfigured or unreachable."""
    url, token, worker = resolve_hub_config(base_dir)
    if not url or not token:
        return True, "local_only"
    res = _request_json(
        "POST",
        "/api/sync/claim",
        {"worker_name": worker, "lead": lead},
        base_dir=base_dir,
        timeout=6.0,
    )
    if not isinstance(res, dict) or "allowed" not in res:
        return True, "hub_unreachable_fallback"
    allowed = bool(res.get("allowed"))
    why = f"{res.get('reason', '')} ({res.get('claimed_by', '')})".strip()
    return allowed, why


def release_failed_leads(*, base_dir: Path | None = None) -> int:
    """Ask Railway Hub to reset Failed/Restricted leads back to Pending and unlock their claims for retry."""
    url, token, worker = resolve_hub_config(base_dir)
    if not url or not token:
        return 0
    res = _request_json(
        "POST",
        "/api/sync/retry-failed",
        {"worker_name": worker},
        base_dir=base_dir,
        timeout=8.0,
    )
    if isinstance(res, dict) and res.get("ok"):
        return int(res.get("reset_count") or 0)
    return 0


def report_event(
    *,
    level: str = "info",
    step: str = "",
    error_code: str = "",
    message: str = "",
    operator_name: str = "",
    detail: str = "",
    base_dir: Path | None = None,
) -> None:
    """Send structured failure/warning/success telemetry to Railway Hub (never raises)."""
    url, token, worker = resolve_hub_config(base_dir)
    if not url or not token:
        return
    _request_json(
        "POST",
        "/api/sync/event",
        {
            "worker_name": worker,
            "level": level,
            "step": step,
            "error_code": error_code,
            "operator_name": operator_name,
            "message": message,
            "detail": detail,
        },
        base_dir=base_dir,
        timeout=5.0,
    )
