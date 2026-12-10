"""SQLite persistence layer for The Lost & Found Detective."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from backend.config import DB_PATH

_DB_LOCK = threading.RLock()


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def short_id(prefix: str) -> str:
    """Generate a readable unique ID such as MATCH-A1B2C3."""
    return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"


class Database:
    """Thread-safe SQLite database wrapper."""

    def __init__(self, db_path: Path | str = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with _DB_LOCK:
            conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS items (
                    id TEXT PRIMARY KEY,
                    report_type TEXT NOT NULL CHECK(report_type IN ('lost', 'found')),
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    private_details TEXT DEFAULT '',
                    category TEXT NOT NULL,
                    location_id TEXT NOT NULL,
                    location_detail TEXT DEFAULT '',
                    event_time TEXT NOT NULL,
                    reporter_name TEXT NOT NULL,
                    reporter_contact TEXT NOT NULL,
                    reporter_role TEXT DEFAULT 'student',
                    image_path TEXT DEFAULT '',
                    visual_features_json TEXT DEFAULT '{}',
                    extracted_attrs_json TEXT DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'OPEN',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS matches (
                    id TEXT PRIMARY KEY,
                    lost_item_id TEXT NOT NULL,
                    found_item_id TEXT NOT NULL,
                    overall_score REAL NOT NULL,
                    visual_score REAL NOT NULL,
                    semantic_score REAL NOT NULL,
                    spatial_score REAL NOT NULL,
                    temporal_score REAL NOT NULL,
                    confidence_tier TEXT NOT NULL,
                    rationale_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'DETECTED',
                    verification_questions_json TEXT NOT NULL DEFAULT '[]',
                    claimant_answers_json TEXT NOT NULL DEFAULT '[]',
                    verification_score REAL DEFAULT 0.0,
                    verification_feedback TEXT DEFAULT '',
                    verification_attempts INTEGER NOT NULL DEFAULT 0,
                    handoff_code TEXT DEFAULT '',
                    handoff_location TEXT DEFAULT '',
                    handoff_slot TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(lost_item_id, found_item_id),
                    FOREIGN KEY(lost_item_id) REFERENCES items(id) ON DELETE CASCADE,
                    FOREIGN KEY(found_item_id) REFERENCES items(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS notifications (
                    id TEXT PRIMARY KEY,
                    recipient_role TEXT NOT NULL,
                    recipient_contact TEXT NOT NULL,
                    match_id TEXT DEFAULT '',
                    item_id TEXT DEFAULT '',
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    channel TEXT DEFAULT 'in_app',
                    is_read INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS agent_events (
                    id TEXT PRIMARY KEY,
                    workflow_id TEXT NOT NULL,
                    agent_name TEXT NOT NULL,
                    action TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'completed',
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_items_type_status ON items(report_type, status);
                CREATE INDEX IF NOT EXISTS idx_matches_score ON matches(overall_score DESC);
                CREATE INDEX IF NOT EXISTS idx_notifs_role_time ON notifications(recipient_role, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_events_workflow ON agent_events(workflow_id);
                """
            )
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA synchronous=NORMAL;")
            except sqlite3.OperationalError:
                pass

    @staticmethod
    def _decode_item(row: sqlite3.Row | None, include_private: bool = False) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        d["visual_features"] = json.loads(d.pop("visual_features_json", "{}") or "{}")
        d["extracted_attrs"] = json.loads(d.pop("extracted_attrs_json", "{}") or "{}")
        if not include_private:
            d["has_private_details"] = bool((d.get("private_details") or "").strip())
            d["private_details"] = ""
        else:
            d["has_private_details"] = bool((d.get("private_details") or "").strip())
        return d

    @staticmethod
    def _decode_match(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        d["rationale"] = json.loads(d.pop("rationale_json", "[]") or "[]")
        d["verification_questions"] = json.loads(d.pop("verification_questions_json", "[]") or "[]")
        d["claimant_answers"] = json.loads(d.pop("claimant_answers_json", "[]") or "[]")
        return d

    def count_items(self) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM items").fetchone()
            return int(row["cnt"]) if row else 0

    def create_item(self, item: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        item_id = item.get("id") or short_id("LOST" if item["report_type"] == "lost" else "FOUND")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO items (
                    id, report_type, title, description, private_details, category,
                    location_id, location_detail, event_time, reporter_name,
                    reporter_contact, reporter_role, image_path, visual_features_json,
                    extracted_attrs_json, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_id,
                    item["report_type"],
                    item["title"],
                    item["description"],
                    item.get("private_details", ""),
                    item["category"],
                    item["location_id"],
                    item.get("location_detail", ""),
                    item["event_time"],
                    item["reporter_name"],
                    item["reporter_contact"],
                    item.get("reporter_role", "student"),
                    item.get("image_path", ""),
                    json.dumps(item.get("visual_features", {})),
                    json.dumps(item.get("extracted_attrs", {})),
                    item.get("status", "OPEN"),
                    item.get("created_at", now),
                    now,
                ),
            )
        created = self.get_item(item_id, include_private=True)
        assert created is not None
        return created

    def get_item(self, item_id: str, include_private: bool = False) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
            return self._decode_item(row, include_private=include_private)

    def list_items(
        self,
        report_type: str | None = None,
        status: str | None = None,
        category: str | None = None,
        include_private: bool = False,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM items WHERE 1=1"
        params: list[Any] = []
        if report_type:
            query += " AND report_type = ?"
            params.append(report_type)
        if status:
            query += " AND status = ?"
            params.append(status)
        if category:
            query += " AND category = ?"
            params.append(category)
        query += " ORDER BY created_at DESC"
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._decode_item(r, include_private=include_private) for r in rows if r]

    def update_item(self, item_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        if not fields:
            return self.get_item(item_id)
        allowed = {
            "title", "description", "private_details", "category", "location_id",
            "location_detail", "event_time", "image_path", "status",
        }
        updates: list[str] = []
        params: list[Any] = []
        for k, v in fields.items():
            if k == "visual_features":
                updates.append("visual_features_json = ?")
                params.append(json.dumps(v))
            elif k == "extracted_attrs":
                updates.append("extracted_attrs_json = ?")
                params.append(json.dumps(v))
            elif k in allowed:
                updates.append(f"{k} = ?")
                params.append(v)
        if not updates:
            return self.get_item(item_id)
        updates.append("updated_at = ?")
        params.append(utc_now_iso())
        params.append(item_id)
        with self.connect() as conn:
            conn.execute(f"UPDATE items SET {', '.join(updates)} WHERE id = ?", params)
        return self.get_item(item_id)

    def upsert_match(self, match: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        now = utc_now_iso()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM matches WHERE lost_item_id = ? AND found_item_id = ?",
                (match["lost_item_id"], match["found_item_id"]),
            ).fetchone()
            if existing:
                match_id = existing["id"]
                conn.execute(
                    """
                    UPDATE matches SET
                        overall_score = ?, visual_score = ?, semantic_score = ?,
                        spatial_score = ?, temporal_score = ?, confidence_tier = ?,
                        rationale_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        match["overall_score"],
                        match["visual_score"],
                        match["semantic_score"],
                        match["spatial_score"],
                        match["temporal_score"],
                        match["confidence_tier"],
                        json.dumps(match.get("rationale", [])),
                        now,
                        match_id,
                    ),
                )
                created = False
            else:
                match_id = match.get("id") or short_id("MATCH")
                conn.execute(
                    """
                    INSERT INTO matches (
                        id, lost_item_id, found_item_id, overall_score, visual_score,
                        semantic_score, spatial_score, temporal_score, confidence_tier,
                        rationale_json, status, verification_questions_json,
                        claimant_answers_json, verification_score, verification_feedback,
                        verification_attempts, handoff_code, handoff_location,
                        handoff_slot, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        match_id,
                        match["lost_item_id"],
                        match["found_item_id"],
                        match["overall_score"],
                        match["visual_score"],
                        match["semantic_score"],
                        match["spatial_score"],
                        match["temporal_score"],
                        match["confidence_tier"],
                        json.dumps(match.get("rationale", [])),
                        match.get("status", "DETECTED"),
                        json.dumps(match.get("verification_questions", [])),
                        json.dumps(match.get("claimant_answers", [])),
                        match.get("verification_score", 0.0),
                        match.get("verification_feedback", ""),
                        match.get("verification_attempts", 0),
                        match.get("handoff_code", ""),
                        match.get("handoff_location", ""),
                        match.get("handoff_slot", ""),
                        now,
                        now,
                    ),
                )
                created = True
        saved = self.get_match(match_id)
        assert saved is not None
        return saved, created

    def get_match(self, match_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
            return self._decode_match(row)

    def list_matches(self, status: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM matches"
        params: list[Any] = []
        if status:
            query += " WHERE status = ?"
            params.append(status)
        query += " ORDER BY overall_score DESC, updated_at DESC"
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._decode_match(r) for r in rows if r]

    def update_match(self, match_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        if not fields:
            return self.get_match(match_id)
        allowed = {
            "status", "verification_score", "verification_feedback",
            "verification_attempts", "handoff_code", "handoff_location", "handoff_slot",
        }
        updates: list[str] = []
        params: list[Any] = []
        for k, v in fields.items():
            if k == "verification_questions":
                updates.append("verification_questions_json = ?")
                params.append(json.dumps(v))
            elif k == "claimant_answers":
                updates.append("claimant_answers_json = ?")
                params.append(json.dumps(v))
            elif k == "rationale":
                updates.append("rationale_json = ?")
                params.append(json.dumps(v))
            elif k in allowed:
                updates.append(f"{k} = ?")
                params.append(v)
        if not updates:
            return self.get_match(match_id)
        updates.append("updated_at = ?")
        params.append(utc_now_iso())
        params.append(match_id)
        with self.connect() as conn:
            conn.execute(f"UPDATE matches SET {', '.join(updates)} WHERE id = ?", params)
        return self.get_match(match_id)

    def create_notification(self, notif: dict[str, Any]) -> dict[str, Any]:
        nid = notif.get("id") or short_id("NOTIF")
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO notifications (
                    id, recipient_role, recipient_contact, match_id, item_id,
                    title, message, channel, is_read, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    nid,
                    notif["recipient_role"],
                    notif.get("recipient_contact", "campus-user"),
                    notif.get("match_id", ""),
                    notif.get("item_id", ""),
                    notif["title"],
                    notif["message"],
                    notif.get("channel", "in_app"),
                    0,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM notifications WHERE id = ?", (nid,)).fetchone()
            return dict(row) if row else {}

    def list_notifications(self, role: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        query = "SELECT * FROM notifications"
        params: list[Any] = []
        if role and role != "all":
            query += " WHERE recipient_role = ?"
            params.append(role)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    def mark_notification_read(self, notif_id: str | None = None) -> None:
        with self.connect() as conn:
            if notif_id:
                conn.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notif_id,))
            else:
                conn.execute("UPDATE notifications SET is_read = 1")

    def log_agent_event(
        self,
        workflow_id: str,
        agent_name: str,
        action: str,
        summary: str,
        details: dict[str, Any] | None = None,
        status: str = "completed",
        duration_ms: int = 0,
    ) -> dict[str, Any]:
        eid = short_id("EVT")
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_events (
                    id, workflow_id, agent_name, action, summary,
                    details_json, status, duration_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    workflow_id,
                    agent_name,
                    action,
                    summary,
                    json.dumps(details or {}),
                    status,
                    duration_ms,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM agent_events WHERE id = ?", (eid,)).fetchone()
            d = dict(row) if row else {}
            if "details_json" in d:
                d["details"] = json.loads(d.pop("details_json") or "{}")
            return d

    def list_agent_events(self, limit: int = 80, workflow_id: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM agent_events"
        params: list[Any] = []
        if workflow_id:
            query += " WHERE workflow_id = ?"
            params.append(workflow_id)
        query += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["details"] = json.loads(d.pop("details_json", "{}") or "{}")
                out.append(d)
            return out

    def get_setting(self, key: str, default: str = "") -> str:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
