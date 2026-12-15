#!/usr/bin/env python3
"""Hosted Railway Control Tower: Multi-PC Fleet Monitor, Failure Diagnostics, & Central Postgres Sync API."""
from __future__ import annotations

import csv
import datetime
import hashlib
import hmac
import io
import json
import mimetypes
import os
import secrets
import urllib.parse
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import hub_db

BASE_DIR = Path(__file__).resolve().parent
HUB_UI_DIR = BASE_DIR / "hub_ui"
COOKIE_NAME = "dt_hub_session"


def _grade_lead_simple(row: dict[str, Any], target_php: int = 15000) -> dict[str, Any]:
    import re

    cap_raw = str(row.get("Truck_Capacity_CBM") or "")
    m_cap = re.search(r"\d+", cap_raw)
    cbm = int(m_cap.group(0)) if m_cap else 0

    rate_val: int | None = None
    compare_val: int | None = None
    for col, unit in (("Rate_PHP_Per_Day", "day"), ("Rate_PHP_Per_Trip", "trip"), ("Rate_PHP_Per_Month", "month")):
        raw = re.sub(r"[^0-9]", "", str(row.get(col) or ""))
        if raw:
            rate_val = int(raw)
            compare_val = int(round(rate_val / 26)) if (unit == "month" and rate_val > target_php) else rate_val
            break

    if rate_val is None or compare_val is None:
        return {"tier": "pending", "label": ""}
    if compare_val <= target_php and cbm > 18:
        return {"tier": "tier1_best", "label": f"Best Value ({cbm} CBM <= ₱15k)"}
    if compare_val <= target_php:
        return {"tier": "on_target", "label": "On Target (<= ₱15k)"}
    return {"tier": "negotiate", "label": "Above ₱15k — Negotiate"}


def _session_sig(password: str, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), f"hub-admin:{password}".encode("utf-8"), hashlib.sha256).hexdigest()


def create_hub_server(
    host: str = "0.0.0.0",
    port: int | None = None,
    *,
    db: hub_db.HubDB | None = None,
    api_token: str | None = None,
    admin_password: str | None = None,
    ui_dir: Path = HUB_UI_DIR,
) -> ThreadingHTTPServer:
    bind_port = int(port if port is not None else os.environ.get("PORT", "8080"))
    store = db or hub_db.HubDB()
    worker_token = (api_token if api_token is not None else os.environ.get("HUB_API_TOKEN", "")).strip()
    admin_pw = (admin_password if admin_password is not None else os.environ.get("HUB_ADMIN_PASSWORD", "")).strip()
    cookie_secret = os.environ.get("HUB_COOKIE_SECRET") or worker_token or secrets.token_hex(24)
    static_root = Path(ui_dir).resolve()

    class HubHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK, extra_headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 2_000_000:
                return {}
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                return {}

        def _check_worker_auth(self) -> bool:
            if not worker_token:
                return True
            auth = (self.headers.get("Authorization") or "").strip()
            if auth.lower().startswith("bearer "):
                got = auth[7:].strip()
                if hmac.compare_digest(got, worker_token):
                    return True
            self._send_json({"ok": False, "error": "Unauthorized worker token"}, status=HTTPStatus.UNAUTHORIZED)
            return False

        def _is_admin_authed(self) -> bool:
            if not admin_pw:
                return True
            # Also allow Bearer HUB_API_TOKEN for API clients
            auth = (self.headers.get("Authorization") or "").strip()
            if worker_token and auth.lower().startswith("bearer ") and hmac.compare_digest(auth[7:].strip(), worker_token):
                return True
            raw_cookie = self.headers.get("Cookie") or ""
            if raw_cookie:
                c = SimpleCookie()
                try:
                    c.load(raw_cookie)
                except Exception:
                    return False
                if COOKIE_NAME in c:
                    expected = _session_sig(admin_pw, cookie_secret)
                    if hmac.compare_digest(c[COOKIE_NAME].value, expected):
                        return True
            return False

        def _serve_static(self, rel_path: str) -> None:
            clean = rel_path.lstrip("/") or "index.html"
            target = (static_root / clean).resolve()
            if not str(target).startswith(str(static_root)) or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            ctype, _ = mimetypes.guess_type(str(target))
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/health":
                self._send_json({"ok": True, "db": store.backend_name, "time": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")})
                return

            if path == "/api/auth/status":
                self._send_json({"ok": True, "auth_required": bool(admin_pw), "authenticated": self._is_admin_authed()})
                return

            # Worker sync pull endpoint
            if path == "/api/sync/leads":
                if not self._check_worker_auth():
                    return
                self._send_json({"ok": True, "leads": store.list_leads(limit=500)})
                return

            if path == "/api/dashboard":
                if not self._is_admin_authed():
                    self._send_json({"ok": False, "error": "Authentication required"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                errors_only = (qs.get("errors_only", ["0"])[0] in ("1", "true", "yes"))
                worker_filter = (qs.get("worker", [""])[0] or "").strip()
                workers = store.list_workers()
                leads = store.list_leads(limit=500)
                for l in leads:
                    l["price_grade"] = _grade_lead_simple(l)
                groups = store.list_groups(limit=300)
                events = store.list_events(limit=150, errors_only=errors_only, worker_name=worker_filter)
                err_events = [e for e in store.list_events(limit=200, errors_only=True)]

                counts: dict[str, int] = {}
                for l in leads:
                    st = l.get("Outreach_Status") or "Pending"
                    counts[st] = counts.get(st, 0) + 1

                self._send_json(
                    {
                        "ok": True,
                        "db_backend": store.backend_name,
                        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                        "workers_online": sum(1 for w in workers if w["online"]),
                        "workers_total": len(workers),
                        "workers": workers,
                        "leads_total": len(leads),
                        "lead_counts": counts,
                        "leads": leads,
                        "groups_total": len(groups),
                        "groups": groups,
                        "errors_recent": len(err_events),
                        "events": events,
                    }
                )
                return

            if path == "/api/export.csv":
                if not self._is_admin_authed():
                    self._send_json({"ok": False, "error": "Authentication required"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                leads = store.list_leads(limit=5000)
                buf = io.StringIO()
                fields = ["Rank"] + [csv_col for _, csv_col in hub_db.LEAD_COL_MAP] + ["found_by_worker", "contacted_by_worker"]
                writer = csv.DictWriter(buf, fieldnames=fields)
                writer.writeheader()
                for row in leads:
                    writer.writerow({k: row.get(k, "") for k in fields})
                raw = buf.getvalue().encode("utf-8-sig")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="dumptruck_shortlist_cloud.csv"')
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if path in ("/", "/index.html", "/styles.css", "/app.js"):
                self._serve_static("index.html" if path == "/" else path)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            body = self._read_json()

            # Admin login / logout
            if path == "/api/auth/login":
                pw = str(body.get("password") or "")
                if not admin_pw or hmac.compare_digest(pw, admin_pw):
                    sig = _session_sig(admin_pw, cookie_secret) if admin_pw else "open"
                    cookie_hdr = f"{COOKIE_NAME}={sig}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800"
                    self._send_json({"ok": True}, extra_headers={"Set-Cookie": cookie_hdr})
                    return
                self._send_json({"ok": False, "error": "Invalid password"}, status=HTTPStatus.UNAUTHORIZED)
                return

            if path == "/api/auth/logout":
                self._send_json(
                    {"ok": True},
                    extra_headers={"Set-Cookie": f"{COOKIE_NAME}=; Path=/; HttpOnly; Max-Age=0"},
                )
                return

            # Worker Sync API
            if path == "/api/sync/heartbeat":
                if not self._check_worker_auth():
                    return
                res = store.upsert_heartbeat(body)
                self._send_json({"ok": True, **res})
                return

            if path == "/api/sync/leads":
                if not self._check_worker_auth():
                    return
                leads = body.get("leads") if isinstance(body.get("leads"), list) else []
                res = store.upsert_leads(leads, worker_name=str(body.get("worker_name") or ""))
                self._send_json({"ok": True, **res})
                return

            if path == "/api/sync/groups":
                if not self._check_worker_auth():
                    return
                groups = body.get("groups") if isinstance(body.get("groups"), list) else []
                n = store.upsert_groups(groups, worker_name=str(body.get("worker_name") or ""))
                self._send_json({"ok": True, "upserted": n})
                return

            if path == "/api/sync/claim":
                if not self._check_worker_auth():
                    return
                lead = body.get("lead") if isinstance(body.get("lead"), dict) else {}
                res = store.claim_lead(lead, worker_name=str(body.get("worker_name") or "worker"))
                self._send_json({"ok": True, **res})
                return

            if path == "/api/sync/event":
                if not self._check_worker_auth():
                    return
                store.record_event(body)
                self._send_json({"ok": True})
                return

            if path == "/api/sync/retry-failed":
                if not self._check_worker_auth():
                    return
                actor = str(body.get("worker_name") or "worker")
                n = store.retry_failed_leads(actor=actor)
                self._send_json({"ok": True, "reset_count": n})
                return

            if path == "/api/leads/retry-failed":
                if not self._is_admin_authed():
                    self._send_json({"ok": False, "error": "Authentication required"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                n = store.retry_failed_leads(actor="admin")
                self._send_json({"ok": True, "reset_count": n, "message": f"Reset {n} failed lead(s) back to Pending."})
                return

            # Admin remote worker pause/resume
            if path == "/api/workers/pause":
                if not self._is_admin_authed():
                    self._send_json({"ok": False, "error": "Authentication required"}, status=HTTPStatus.UNAUTHORIZED)
                    return
                wname = str(body.get("worker_name") or "").strip()
                paused = bool(body.get("paused", True))
                if not wname or not store.set_worker_remote_pause(wname, paused):
                    self._send_json({"ok": False, "error": "Worker not found"}, status=HTTPStatus.NOT_FOUND)
                    return
                store.record_event(
                    {
                        "worker_name": wname,
                        "level": "warn" if paused else "info",
                        "step": "remote_control",
                        "error_code": "remote_pause" if paused else "remote_resume",
                        "message": f"Admin {'paused' if paused else 'resumed'} worker from Railway Hub",
                    }
                )
                self._send_json({"ok": True, "worker_name": wname, "remote_pause": paused})
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return ThreadingHTTPServer((host, bind_port), HubHandler)


def main() -> int:
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8080"))
    db = hub_db.HubDB()
    server = create_hub_server(host=host, port=port, db=db)
    print(f"[DumpTruck Hub] Online on http://{host}:{port} (db={db.backend_name})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[DumpTruck Hub] Stopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
