"""Central Control Tower database layer (PostgreSQL on Railway + SQLite local fallback)."""
from __future__ import annotations

import datetime
import hashlib
import os
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None  # type: ignore[assignment]
    dict_row = None  # type: ignore[assignment]


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def normalize_ph_phone(phone: str) -> str:
    digits = re.sub(r"[^0-9]", "", str(phone or ""))
    if digits.startswith("639") and len(digits) == 12:
        digits = "0" + digits[2:]
    if len(digits) == 11 and digits.startswith("09"):
        return digits
    return ""


def normalize_profile_url(url: str) -> str:
    raw = str(url or "").strip().split("?")[0].rstrip("/")
    if not raw:
        return ""
    m_mkt = re.search(r"/(?:marketplace/profile|groups/[^/]+/user)/(\d+)", str(url or ""), re.I)
    if m_mkt:
        return f"https://www.facebook.com/profile.php?id={m_mkt.group(1)}"
    m_pid = re.search(r"profile\.php\?id=(\d+)", str(url or ""), re.I)
    if m_pid:
        return f"https://www.facebook.com/profile.php?id={m_pid.group(1)}"
    return raw


def compute_lead_dedupe_key(lead: dict[str, Any]) -> str:
    """Stable dedupe key across multiple worker PCs (profile URL > phone > post URL > operator name)."""
    prof = normalize_profile_url(str(lead.get("Author_Profile_URL") or lead.get("author_profile_url") or "")).lower()
    if prof:
        return f"prof:{prof}"
    phone = normalize_ph_phone(str(lead.get("Phone_Number") or lead.get("phone_number") or ""))
    if phone:
        return f"phone:{phone}"
    post = str(lead.get("Post_URL") or lead.get("post_url") or "").strip().split("?")[0].rstrip("/").lower()
    if post:
        return f"post:{post}"
    op = str(lead.get("Operator_Name") or lead.get("operator_name") or "").strip().lower()
    if op and op not in ("facebook operator", "anonymous participant", "group member"):
        return f"op:{op}"
    blob = f"{op}|{str(lead.get('Post_Snippet') or lead.get('post_snippet') or '')[:100]}"
    return "hash:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


LEAD_COL_MAP: tuple[tuple[str, str], ...] = (
    ("operator_name", "Operator_Name"),
    ("group_name", "Group_Name"),
    ("group_url", "Group_URL"),
    ("post_url", "Post_URL"),
    ("author_profile_url", "Author_Profile_URL"),
    ("messenger_thread_id", "Messenger_Thread_ID"),
    ("truck_capacity_cbm", "Truck_Capacity_CBM"),
    ("truck_type", "Truck_Type"),
    ("unit_count", "Unit_Count"),
    ("location", "Location"),
    ("rate_php_per_month", "Rate_PHP_Per_Month"),
    ("rate_php_per_day", "Rate_PHP_Per_Day"),
    ("rate_php_per_trip", "Rate_PHP_Per_Trip"),
    ("rate_php_per_cbm", "Rate_PHP_Per_CBM"),
    ("driver_included", "Driver_Included"),
    ("fuel_included", "Fuel_Included"),
    ("availability", "Availability"),
    ("phone_number", "Phone_Number"),
    ("outreach_status", "Outreach_Status"),
    ("comment_status", "Comment_Status"),
    ("dm_status", "DM_Status"),
    ("date_found", "Date_Found"),
    ("date_contacted", "Date_Contacted"),
    ("post_snippet", "Post_Snippet"),
    ("notes", "Notes"),
)

STATUS_RANK = {"": 0, "Pending": 1, "Failed": 2, "Restricted": 2, "Contacted": 3, "Replied": 4, "Quoted": 5, "Booked": 6}


def _better_status(cur: str, new: str) -> str:
    c = (cur or "").strip()
    n = (new or "").strip()
    if not n:
        return c
    if STATUS_RANK.get(n, 0) >= STATUS_RANK.get(c, 0):
        return n
    return c


class HubDB:
    """Thread-safe persistence supporting Railway PostgreSQL (`DATABASE_URL`) and local SQLite."""

    def __init__(self, database_url: str | None = None, sqlite_path: Path | str | None = None) -> None:
        raw_url = (database_url if database_url is not None else os.environ.get("DATABASE_URL", "")).strip()
        self.is_postgres = raw_url.startswith("postgres://") or raw_url.startswith("postgresql://")
        self.database_url = raw_url
        self.sqlite_path = Path(sqlite_path) if sqlite_path else Path("data/hub.db")
        self._lock = threading.Lock()
        if self.is_postgres and psycopg is None:
            raise RuntimeError("DATABASE_URL is PostgreSQL but `psycopg` is not installed. Run `pip install psycopg[binary]`.")
        self.init_schema()

    @property
    def backend_name(self) -> str:
        return "postgres" if self.is_postgres else "sqlite"

    def _connect(self):
        if self.is_postgres:
            assert psycopg is not None
            return psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=10)
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.sqlite_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _ph(self, sql: str) -> str:
        """Translate `?` placeholders to `%s` when running against PostgreSQL."""
        return sql.replace("?", "%s") if self.is_postgres else sql

    def _query_all(self, conn, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        cur = conn.cursor()
        cur.execute(self._ph(sql), params)
        rows = cur.fetchall()
        return [dict(r) for r in rows]

    def _query_one(self, conn, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        rows = self._query_all(conn, sql, params)
        return rows[0] if rows else None

    def _exec(self, conn, sql: str, params: tuple[Any, ...] = ()) -> None:
        cur = conn.cursor()
        cur.execute(self._ph(sql), params)

    def init_schema(self) -> None:
        id_col = "BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY" if self.is_postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"
        stmts = [
            """
            CREATE TABLE IF NOT EXISTS workers (
                worker_name TEXT PRIMARY KEY,
                host TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'online',
                phase TEXT NOT NULL DEFAULT 'idle',
                cdp_online INTEGER NOT NULL DEFAULT 0,
                paused INTEGER NOT NULL DEFAULT 0,
                remote_pause INTEGER NOT NULL DEFAULT 0,
                daily_cap_override INTEGER,
                engaged_today INTEGER NOT NULL DEFAULT 0,
                daily_cap INTEGER NOT NULL DEFAULT 20,
                leads_total INTEGER NOT NULL DEFAULT 0,
                groups_total INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '',
                last_log_tail TEXT NOT NULL DEFAULT '',
                app_version TEXT NOT NULL DEFAULT '',
                last_seen_at TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT ''
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS leads (
                id {id_col},
                dedupe_key TEXT NOT NULL UNIQUE,
                operator_name TEXT NOT NULL DEFAULT '',
                group_name TEXT NOT NULL DEFAULT '',
                group_url TEXT NOT NULL DEFAULT '',
                post_url TEXT NOT NULL DEFAULT '',
                author_profile_url TEXT NOT NULL DEFAULT '',
                messenger_thread_id TEXT NOT NULL DEFAULT '',
                truck_capacity_cbm TEXT NOT NULL DEFAULT '',
                truck_type TEXT NOT NULL DEFAULT '',
                unit_count TEXT NOT NULL DEFAULT '',
                location TEXT NOT NULL DEFAULT '',
                rate_php_per_month TEXT NOT NULL DEFAULT '',
                rate_php_per_day TEXT NOT NULL DEFAULT '',
                rate_php_per_trip TEXT NOT NULL DEFAULT '',
                rate_php_per_cbm TEXT NOT NULL DEFAULT '',
                driver_included TEXT NOT NULL DEFAULT '',
                fuel_included TEXT NOT NULL DEFAULT '',
                availability TEXT NOT NULL DEFAULT '',
                phone_number TEXT NOT NULL DEFAULT '',
                phone_norm TEXT NOT NULL DEFAULT '',
                outreach_status TEXT NOT NULL DEFAULT 'Pending',
                comment_status TEXT NOT NULL DEFAULT 'Pending',
                dm_status TEXT NOT NULL DEFAULT 'Pending',
                date_found TEXT NOT NULL DEFAULT '',
                date_contacted TEXT NOT NULL DEFAULT '',
                post_snippet TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                found_by_worker TEXT NOT NULL DEFAULT '',
                contacted_by_worker TEXT NOT NULL DEFAULT '',
                claimed_by_worker TEXT NOT NULL DEFAULT '',
                claimed_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT ''
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_leads_status ON leads (outreach_status)",
            "CREATE INDEX IF NOT EXISTS idx_leads_phone ON leads (phone_norm)",
            "CREATE INDEX IF NOT EXISTS idx_leads_profile ON leads (author_profile_url)",
            """
            CREATE TABLE IF NOT EXISTS groups (
                group_id TEXT PRIMARY KEY,
                group_name TEXT NOT NULL DEFAULT '',
                group_url TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT '',
                member_count TEXT NOT NULL DEFAULT '',
                privacy TEXT NOT NULL DEFAULT 'Unknown',
                status TEXT NOT NULL DEFAULT 'Active',
                last_scanned TEXT NOT NULL DEFAULT '',
                matching_posts_found INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                updated_by_worker TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT ''
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS events (
                id {id_col},
                worker_name TEXT NOT NULL DEFAULT '',
                level TEXT NOT NULL DEFAULT 'info',
                step TEXT NOT NULL DEFAULT '',
                error_code TEXT NOT NULL DEFAULT '',
                operator_name TEXT NOT NULL DEFAULT '',
                message TEXT NOT NULL DEFAULT '',
                detail TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT ''
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_events_created ON events (created_at)",
            "CREATE INDEX IF NOT EXISTS idx_events_level ON events (level)",
            "CREATE INDEX IF NOT EXISTS idx_events_worker ON events (worker_name)",
        ]
        with self._lock:
            conn = self._connect()
            try:
                for sql in stmts:
                    self._exec(conn, sql)
                conn.commit()
            finally:
                conn.close()

    # ---------- Workers & Heartbeats ----------

    def upsert_heartbeat(self, payload: dict[str, Any]) -> dict[str, Any]:
        worker = str(payload.get("worker_name") or "worker").strip()[:80]
        now = _utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = self._query_one(conn, "SELECT * FROM workers WHERE worker_name = ?", (worker,))
                remote_pause = int(existing["remote_pause"]) if existing else 0
                cap_override = existing["daily_cap_override"] if existing else None
                last_err = str(payload.get("last_error") or (existing["last_error"] if existing else ""))[:500]
                if payload.get("clear_error"):
                    last_err = ""
                log_tail = str(payload.get("last_log_tail") or "")[-8000:]
                if existing:
                    self._exec(
                        conn,
                        """
                        UPDATE workers SET
                            host=?, status=?, phase=?, cdp_online=?, paused=?,
                            engaged_today=?, daily_cap=?, leads_total=?, groups_total=?,
                            last_error=?, last_log_tail=?, app_version=?, last_seen_at=?, updated_at=?
                        WHERE worker_name=?
                        """,
                        (
                            str(payload.get("host") or existing["host"])[:120],
                            str(payload.get("status") or "online")[:40],
                            str(payload.get("phase") or "idle")[:60],
                            1 if payload.get("cdp_online") else 0,
                            1 if payload.get("paused") else 0,
                            int(payload.get("engaged_today") or 0),
                            int(payload.get("daily_cap") if payload.get("daily_cap") is not None else 20),
                            int(payload.get("leads_total") or 0),
                            int(payload.get("groups_total") or 0),
                            last_err,
                            log_tail or existing["last_log_tail"],
                            str(payload.get("app_version") or existing["app_version"])[:40],
                            now,
                            now,
                            worker,
                        ),
                    )
                else:
                    self._exec(
                        conn,
                        """
                        INSERT INTO workers (
                            worker_name, host, status, phase, cdp_online, paused, remote_pause,
                            engaged_today, daily_cap, leads_total, groups_total,
                            last_error, last_log_tail, app_version, last_seen_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            worker,
                            str(payload.get("host") or "")[:120],
                            str(payload.get("status") or "online")[:40],
                            str(payload.get("phase") or "idle")[:60],
                            1 if payload.get("cdp_online") else 0,
                            1 if payload.get("paused") else 0,
                            int(payload.get("engaged_today") or 0),
                            int(payload.get("daily_cap") if payload.get("daily_cap") is not None else 20),
                            int(payload.get("leads_total") or 0),
                            int(payload.get("groups_total") or 0),
                            last_err,
                            log_tail,
                            str(payload.get("app_version") or "")[:40],
                            now,
                            now,
                        ),
                    )
                conn.commit()
                return {
                    "worker_name": worker,
                    "remote_pause": bool(remote_pause),
                    "daily_cap_override": cap_override,
                    "server_time": now,
                }
            finally:
                conn.close()

    def set_worker_remote_pause(self, worker_name: str, paused: bool) -> bool:
        now = _utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = self._query_one(conn, "SELECT worker_name FROM workers WHERE worker_name = ?", (worker_name,))
                if not existing:
                    return False
                self._exec(
                    conn,
                    "UPDATE workers SET remote_pause = ?, updated_at = ? WHERE worker_name = ?",
                    (1 if paused else 0, now, worker_name),
                )
                conn.commit()
                return True
            finally:
                conn.close()

    def list_workers(self) -> list[dict[str, Any]]:
        now_dt = datetime.datetime.now(datetime.timezone.utc)
        with self._lock:
            conn = self._connect()
            try:
                rows = self._query_all(conn, "SELECT * FROM workers ORDER BY worker_name ASC")
            finally:
                conn.close()
        out = []
        for r in rows:
            item = dict(r)
            age_s = 999999
            try:
                dt = datetime.datetime.fromisoformat(str(item.get("last_seen_at") or ""))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=datetime.timezone.utc)
                age_s = max(0, int((now_dt - dt).total_seconds()))
            except Exception:
                pass
            item["age_seconds"] = age_s
            item["online"] = age_s <= 180
            item["cdp_online"] = bool(item.get("cdp_online"))
            item["paused"] = bool(item.get("paused"))
            item["remote_pause"] = bool(item.get("remote_pause"))
            out.append(item)
        return out

    # ---------- Leads & Global Multi-PC Deduplication / Claims ----------

    def _find_existing_lead(self, conn, dedupe_key: str, prof: str, phone_norm: str, post_url: str, op_name: str) -> dict[str, Any] | None:
        row = self._query_one(conn, "SELECT * FROM leads WHERE dedupe_key = ?", (dedupe_key,))
        if row:
            return row
        if prof:
            row = self._query_one(conn, "SELECT * FROM leads WHERE lower(author_profile_url) = ?", (prof.lower(),))
            if row:
                return row
        if phone_norm:
            row = self._query_one(conn, "SELECT * FROM leads WHERE phone_norm = ?", (phone_norm,))
            if row:
                return row
        if post_url:
            row = self._query_one(conn, "SELECT * FROM leads WHERE lower(post_url) = ?", (post_url.lower(),))
            if row:
                return row
        op_low = (op_name or "").strip().lower()
        if op_low and op_low not in ("facebook operator", "anonymous participant", "group member"):
            row = self._query_one(conn, "SELECT * FROM leads WHERE lower(operator_name) = ?", (op_low,))
            if row:
                return row
        return None

    def upsert_leads(self, leads: list[dict[str, Any]], worker_name: str = "") -> dict[str, int]:
        now = _utc_now_iso()
        inserted = 0
        updated = 0
        with self._lock:
            conn = self._connect()
            try:
                for raw in leads:
                    if not isinstance(raw, dict):
                        continue
                    vals: dict[str, str] = {}
                    for db_col, csv_col in LEAD_COL_MAP:
                        v = raw.get(csv_col)
                        if v is None:
                            v = raw.get(db_col)
                        vals[db_col] = str(v or "").strip()
                    vals["author_profile_url"] = normalize_profile_url(vals["author_profile_url"])
                    phone_norm = normalize_ph_phone(vals["phone_number"])
                    dkey = compute_lead_dedupe_key(vals)

                    existing = self._find_existing_lead(
                        conn, dkey, vals["author_profile_url"], phone_norm, vals["post_url"], vals["operator_name"]
                    )
                    if existing:
                        merged = {}
                        for db_col, _ in LEAD_COL_MAP:
                            cur_v = str(existing.get(db_col) or "").strip()
                            new_v = vals[db_col]
                            if db_col == "outreach_status":
                                merged[db_col] = _better_status(cur_v, new_v)
                            elif db_col in ("comment_status", "dm_status"):
                                merged[db_col] = "Sent" if ("Sent" in (cur_v, new_v)) else (new_v or cur_v or "Pending")
                            else:
                                merged[db_col] = new_v if (new_v and (not cur_v or db_col in ("messenger_thread_id", "date_contacted", "notes", "rate_php_per_day", "rate_php_per_month", "rate_php_per_trip", "rate_php_per_cbm", "driver_included", "fuel_included"))) else cur_v
                        contacted_by = str(existing.get("contacted_by_worker") or "")
                        if not contacted_by and merged["outreach_status"] in ("Contacted", "Replied", "Quoted") and worker_name:
                            contacted_by = worker_name
                        self._exec(
                            conn,
                            """
                            UPDATE leads SET
                                operator_name=?, group_name=?, group_url=?, post_url=?, author_profile_url=?,
                                messenger_thread_id=?, truck_capacity_cbm=?, truck_type=?, unit_count=?, location=?,
                                rate_php_per_month=?, rate_php_per_day=?, rate_php_per_trip=?, rate_php_per_cbm=?,
                                driver_included=?, fuel_included=?, availability=?, phone_number=?, phone_norm=?,
                                outreach_status=?, comment_status=?, dm_status=?, date_found=?, date_contacted=?,
                                post_snippet=?, notes=?, contacted_by_worker=?, updated_at=?
                            WHERE id=?
                            """,
                            (
                                merged["operator_name"], merged["group_name"], merged["group_url"], merged["post_url"],
                                merged["author_profile_url"], merged["messenger_thread_id"], merged["truck_capacity_cbm"],
                                merged["truck_type"], merged["unit_count"], merged["location"],
                                merged["rate_php_per_month"], merged["rate_php_per_day"], merged["rate_php_per_trip"],
                                merged["rate_php_per_cbm"], merged["driver_included"], merged["fuel_included"],
                                merged["availability"], merged["phone_number"], phone_norm or existing.get("phone_norm", ""),
                                merged["outreach_status"], merged["comment_status"], merged["dm_status"],
                                merged["date_found"], merged["date_contacted"], merged["post_snippet"], merged["notes"],
                                contacted_by, now, existing["id"],
                            ),
                        )
                        updated += 1
                    else:
                        out_st = vals["outreach_status"] or "Pending"
                        contacted_by = worker_name if out_st in ("Contacted", "Replied", "Quoted") else ""
                        self._exec(
                            conn,
                            """
                            INSERT INTO leads (
                                dedupe_key, operator_name, group_name, group_url, post_url, author_profile_url,
                                messenger_thread_id, truck_capacity_cbm, truck_type, unit_count, location,
                                rate_php_per_month, rate_php_per_day, rate_php_per_trip, rate_php_per_cbm,
                                driver_included, fuel_included, availability, phone_number, phone_norm,
                                outreach_status, comment_status, dm_status, date_found, date_contacted,
                                post_snippet, notes, found_by_worker, contacted_by_worker, created_at, updated_at
                            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                            """,
                            (
                                dkey, vals["operator_name"], vals["group_name"], vals["group_url"], vals["post_url"],
                                vals["author_profile_url"], vals["messenger_thread_id"], vals["truck_capacity_cbm"],
                                vals["truck_type"], vals["unit_count"], vals["location"],
                                vals["rate_php_per_month"], vals["rate_php_per_day"], vals["rate_php_per_trip"],
                                vals["rate_php_per_cbm"], vals["driver_included"], vals["fuel_included"],
                                vals["availability"], vals["phone_number"], phone_norm, out_st,
                                vals["comment_status"] or "Pending", vals["dm_status"] or "Pending",
                                vals["date_found"] or now[:10], vals["date_contacted"],
                                vals["post_snippet"], vals["notes"], worker_name, contacted_by, now, now,
                            ),
                        )
                        inserted += 1
                conn.commit()
            finally:
                conn.close()
        return {"inserted": inserted, "updated": updated}

    def claim_lead(self, lead: dict[str, Any], worker_name: str) -> dict[str, Any]:
        """Atomically claim a lead so two PCs never DM the same dump truck operator."""
        now = _utc_now_iso()
        prof = normalize_profile_url(str(lead.get("Author_Profile_URL") or lead.get("author_profile_url") or ""))
        phone = normalize_ph_phone(str(lead.get("Phone_Number") or lead.get("phone_number") or ""))
        post = str(lead.get("Post_URL") or lead.get("post_url") or "").strip()
        op = str(lead.get("Operator_Name") or lead.get("operator_name") or "").strip()
        dkey = compute_lead_dedupe_key(lead)

        with self._lock:
            conn = self._connect()
            try:
                existing = self._find_existing_lead(conn, dkey, prof, phone, post, op)
                if existing:
                    st = str(existing.get("outreach_status") or "Pending")
                    claimed_by = str(existing.get("claimed_by_worker") or "")
                    if st in ("Contacted", "Replied", "Quoted", "Booked"):
                        return {"allowed": False, "reason": f"already_{st.lower()}", "claimed_by": existing.get("contacted_by_worker") or claimed_by}
                    if claimed_by and claimed_by != worker_name:
                        return {"allowed": False, "reason": "claimed_by_other_worker", "claimed_by": claimed_by}
                    self._exec(
                        conn,
                        "UPDATE leads SET claimed_by_worker=?, claimed_at=?, updated_at=? WHERE id=?",
                        (worker_name, now, now, existing["id"]),
                    )
                    conn.commit()
                    return {"allowed": True, "reason": "claimed", "claimed_by": worker_name}

                # Lead not yet in DB: insert & claim atomically
                self._exec(
                    conn,
                    """
                    INSERT INTO leads (
                        dedupe_key, operator_name, author_profile_url, post_url, phone_number, phone_norm,
                        outreach_status, found_by_worker, claimed_by_worker, claimed_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'Pending', ?, ?, ?, ?, ?)
                    """,
                    (
                        dkey, op or "Facebook Operator", prof, post, str(lead.get("Phone_Number") or ""), phone,
                        worker_name, worker_name, now, now, now,
                    ),
                )
                conn.commit()
                return {"allowed": True, "reason": "inserted_and_claimed", "claimed_by": worker_name}
            finally:
                conn.close()

    def list_leads(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = self._query_all(conn, "SELECT * FROM leads ORDER BY id DESC LIMIT ?", (int(limit),))
            finally:
                conn.close()
        out = []
        for idx, r in enumerate(rows, 1):
            item: dict[str, Any] = {"Rank": str(idx), "id": r["id"]}
            for db_col, csv_col in LEAD_COL_MAP:
                item[csv_col] = str(r.get(db_col) or "")
            item["found_by_worker"] = str(r.get("found_by_worker") or "")
            item["contacted_by_worker"] = str(r.get("contacted_by_worker") or "")
            item["claimed_by_worker"] = str(r.get("claimed_by_worker") or "")
            item["updated_at"] = str(r.get("updated_at") or "")
            out.append(item)
        return out

    # ---------- Groups ----------

    def upsert_groups(self, groups: list[dict[str, Any]], worker_name: str = "") -> int:
        now = _utc_now_iso()
        count = 0
        with self._lock:
            conn = self._connect()
            try:
                for g in groups:
                    if not isinstance(g, dict):
                        continue
                    gid = str(g.get("Group_ID") or g.get("group_id") or "").strip()
                    if not gid:
                        continue
                    hits_raw = re.sub(r"[^0-9]", "", str(g.get("Matching_Posts_Found") or g.get("matching_posts_found") or "0"))
                    hits = int(hits_raw) if hits_raw else 0
                    ex = self._query_one(conn, "SELECT * FROM groups WHERE group_id = ?", (gid,))
                    if ex:
                        self._exec(
                            conn,
                            """
                            UPDATE groups SET
                                group_name=?, group_url=?, source=?, member_count=?, privacy=?,
                                status=?, last_scanned=?, matching_posts_found=?, notes=?,
                                updated_by_worker=?, updated_at=?
                            WHERE group_id=?
                            """,
                            (
                                str(g.get("Group_Name") or ex["group_name"]),
                                str(g.get("Group_URL") or ex["group_url"]),
                                str(g.get("Source") or ex["source"]),
                                str(g.get("Member_Count") or ex["member_count"]),
                                str(g.get("Privacy") or ex["privacy"]),
                                str(g.get("Status") or ex["status"]),
                                str(g.get("Last_Scanned") or ex["last_scanned"]),
                                max(hits, int(ex.get("matching_posts_found") or 0)),
                                str(g.get("Notes") or ex["notes"]),
                                worker_name or ex["updated_by_worker"],
                                now,
                                gid,
                            ),
                        )
                    else:
                        self._exec(
                            conn,
                            """
                            INSERT INTO groups (
                                group_id, group_name, group_url, source, member_count, privacy,
                                status, last_scanned, matching_posts_found, notes, updated_by_worker, updated_at
                            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                            """,
                            (
                                gid,
                                str(g.get("Group_Name") or gid),
                                str(g.get("Group_URL") or f"https://www.facebook.com/groups/{gid}/"),
                                str(g.get("Source") or "search"),
                                str(g.get("Member_Count") or ""),
                                str(g.get("Privacy") or "Unknown"),
                                str(g.get("Status") or "Active"),
                                str(g.get("Last_Scanned") or ""),
                                hits,
                                str(g.get("Notes") or ""),
                                worker_name,
                                now,
                            ),
                        )
                    count += 1
                conn.commit()
            finally:
                conn.close()
        return count

    def list_groups(self, limit: int = 300) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = self._query_all(
                    conn,
                    "SELECT * FROM groups ORDER BY matching_posts_found DESC, group_name ASC LIMIT ?",
                    (int(limit),),
                )
            finally:
                conn.close()
        return [
            {
                "Group_ID": str(r["group_id"]),
                "Group_Name": str(r["group_name"]),
                "Group_URL": str(r["group_url"]),
                "Source": str(r["source"]),
                "Member_Count": str(r["member_count"]),
                "Privacy": str(r["privacy"]),
                "Status": str(r["status"]),
                "Last_Scanned": str(r["last_scanned"]),
                "Matching_Posts_Found": str(r["matching_posts_found"]),
                "Notes": str(r["notes"]),
                "updated_by_worker": str(r.get("updated_by_worker") or ""),
            }
            for r in rows
        ]

    # ---------- Error & Activity Telemetry Events ----------

    def retry_failed_leads(self, actor: str = "admin") -> int:
        """Reset Failed/Restricted leads back to Pending and release their global claim lock for retry by another account/PC."""
        now = _utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                rows = self._query_all(
                    conn,
                    """
                    SELECT id FROM leads
                    WHERE outreach_status IN ('Failed', 'Restricted')
                       OR (dm_status = 'Restricted' AND outreach_status NOT IN ('Contacted', 'Replied', 'Quoted', 'Booked'))
                    """,
                )
                count = len(rows)
                if count:
                    self._exec(
                        conn,
                        """
                        UPDATE leads SET
                            outreach_status = 'Pending',
                            dm_status = CASE WHEN dm_status = 'Sent' THEN 'Sent' ELSE 'Pending' END,
                            comment_status = CASE WHEN comment_status = 'Sent' THEN 'Sent' ELSE 'Pending' END,
                            claimed_by_worker = '',
                            claimed_at = '',
                            updated_at = ?
                        WHERE outreach_status IN ('Failed', 'Restricted')
                           OR (dm_status = 'Restricted' AND outreach_status NOT IN ('Contacted', 'Replied', 'Quoted', 'Booked'))
                        """,
                        (now,),
                    )
                    self._exec(
                        conn,
                        """
                        INSERT INTO events (worker_name, level, step, error_code, operator_name, message, detail, created_at)
                        VALUES (?, 'info', 'retry_failed', '', '', ?, '', ?)
                        """,
                        (
                            str(actor or "admin")[:80],
                            f"Reset {count} failed/restricted lead(s) to Pending and released claim locks for retry",
                            now,
                        ),
                    )
                conn.commit()
            finally:
                conn.close()
        return count

    def record_event(self, payload: dict[str, Any]) -> None:
        now = _utc_now_iso()
        worker = str(payload.get("worker_name") or "worker").strip()[:80]
        level = str(payload.get("level") or "info").lower().strip()[:16]
        step = str(payload.get("step") or "").strip()[:40]
        code = str(payload.get("error_code") or "").strip()[:80]
        op = str(payload.get("operator_name") or "").strip()[:120]
        msg = str(payload.get("message") or "").strip()[:600]
        detail = str(payload.get("detail") or "").strip()[:2000]
        with self._lock:
            conn = self._connect()
            try:
                self._exec(
                    conn,
                    """
                    INSERT INTO events (worker_name, level, step, error_code, operator_name, message, detail, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (worker, level, step, code, op, msg, detail, now),
                )
                if level in ("error", "critical") and worker:
                    self._exec(
                        conn,
                        "UPDATE workers SET last_error = ?, updated_at = ? WHERE worker_name = ?",
                        (f"[{step or 'err'}] {code}: {msg}"[:500], now, worker),
                    )
                conn.commit()
            finally:
                conn.close()

    def list_events(self, *, limit: int = 120, errors_only: bool = False, worker_name: str = "") -> list[dict[str, Any]]:
        where = []
        params: list[Any] = []
        if errors_only:
            where.append("level IN ('warn', 'error', 'critical')")
        if worker_name:
            where.append("worker_name = ?")
            params.append(worker_name)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        sql = f"SELECT * FROM events {clause} ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            conn = self._connect()
            try:
                return self._query_all(conn, sql, tuple(params))
            finally:
                conn.close()
