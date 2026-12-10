"""Main HTTP server & REST API for The Lost & Found Detective.

Vercel entrypoint: this file lives at api/index.py and exposes a top-level
`handler` (BaseHTTPRequestHandler subclass). Locally you can still run:
    python api/index.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# Make the repo root importable so `from backend...` works from api/index.py
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import base64
import json
import mimetypes
import os
import re
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from backend.agents import AgentOrchestrator
from backend.config import BASE_DIR, CAMPUS_LOCATIONS, CATEGORIES, STATIC_DIR, UPLOAD_DIR
from backend.db import Database, utc_now_iso
from backend.seed_data import seed_initial_cases

MAX_UPLOAD_BYTES = 8 * 1024 * 1024  # 8 MB

# On Vercel the filesystem is read-only except /tmp
ON_VERCEL = bool(os.environ.get("VERCEL"))
RUNTIME_UPLOAD_DIR = Path("/tmp/uploads") if ON_VERCEL else UPLOAD_DIR


def load_dotenv(env_path: Path | None = None) -> None:
    """Load KEY=VALUE pairs from .env into os.environ without overwriting existing vars."""
    path = env_path or (BASE_DIR / ".env")
    if not path.exists() or not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, val)


def _safe_filename(ext: str) -> str:
    clean_ext = re.sub(r"[^a-z0-9]", "", ext.lower()) or "png"
    if clean_ext == "jpeg":
        clean_ext = "jpg"
    if clean_ext not in {"png", "jpg", "webp", "gif"}:
        clean_ext = "png"
    return f"upload_{uuid.uuid4().hex[:10]}.{clean_ext}"


def _save_data_url_image(data_url: str, filename_hint: str = "", upload_dir: Path = RUNTIME_UPLOAD_DIR) -> tuple[Path, str]:
    upload_dir.mkdir(parents=True, exist_ok=True)
    header, _, b64_part = data_url.partition(",")
    if not b64_part:
        raise ValueError("Invalid image data URL")
    ext = "png"
    if "image/jpeg" in header or filename_hint.lower().endswith((".jpg", ".jpeg")):
        ext = "jpg"
    elif "image/webp" in header or filename_hint.lower().endswith(".webp"):
        ext = "webp"
    raw = base64.b64decode(b64_part)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError("Image exceeds 8 MB limit")
    fname = _safe_filename(ext)
    out_path = upload_dir / fname
    out_path.write_bytes(raw)
    return out_path, f"/uploads/{fname}"


def _build_dashboard_payload(db: Database, role: str = "all") -> dict[str, Any]:
    items = db.list_items(include_private=False)
    items_by_id = {it["id"]: it for it in items}
    matches_raw = db.list_matches()
    matches: list[dict[str, Any]] = []
    for m in matches_raw:
        enriched = dict(m)
        enriched["lost_item"] = items_by_id.get(m["lost_item_id"])
        enriched["found_item"] = items_by_id.get(m["found_item_id"])
        matches.append(enriched)

    notifications = db.list_notifications(role=role, limit=60)
    agent_events = db.list_agent_events(limit=60)

    total_lost = sum(1 for it in items if it["report_type"] == "lost")
    total_found = sum(1 for it in items if it["report_type"] == "found")
    recovered_items = sum(1 for it in items if it["status"] == "RECOVERED")
    active_matches = sum(1 for m in matches if m["status"] not in {"REJECTED", "RECOVERED"})
    verified_or_recovered = sum(
        1 for m in matches if m["status"] in {"VERIFIED", "HANDOFF_SCHEDULED", "RECOVERED"}
    )
    unread_notifs = sum(1 for n in notifications if not n["is_read"])

    gemini_key = db.get_setting("gemini_api_key", "") or os.environ.get("GEMINI_API_KEY", "")
    return {
        "items": items,
        "matches": matches,
        "notifications": notifications,
        "agent_events": agent_events,
        "stats": {
            "total_items": len(items),
            "total_lost": total_lost,
            "total_found": total_found,
            "active_matches": active_matches,
            "verified_or_recovered": verified_or_recovered,
            "recovered_items": recovered_items,
            "unread_notifications": unread_notifs,
        },
        "gemini_configured": bool(gemini_key.strip()),
    }


def make_handler(
    db: Database,
    orchestrator: AgentOrchestrator,
    static_dir: Path = STATIC_DIR,
    upload_dir: Path = RUNTIME_UPLOAD_DIR,
):
    """Build a request handler class bound to the provided Database and AgentOrchestrator."""

    class DetectiveHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Keep stdout clean during tests; minimal logging when running interactively
            if os.environ.get("DETECTIVE_QUIET") != "1":
                super().log_message(format, *args)

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, file_path: Path) -> None:
            if not file_path.exists() or not file_path.is_file():
                self._send_json({"error": "File not found"}, HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(file_path))
            data = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            if length > MAX_UPLOAD_BYTES * 2:
                raise ValueError("Payload too large")
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/api/health":
                gemini_key = db.get_setting("gemini_api_key", "") or os.environ.get("GEMINI_API_KEY", "")
                self._send_json(
                    {
                        "ok": True,
                        "items": db.count_items(),
                        "matches": len(db.list_matches()),
                        "gemini_configured": bool(gemini_key.strip()),
                    }
                )
                return

            if path == "/api/meta":
                gemini_key = db.get_setting("gemini_api_key", "") or os.environ.get("GEMINI_API_KEY", "")
                self._send_json(
                    {
                        "locations": CAMPUS_LOCATIONS,
                        "categories": CATEGORIES,
                        "gemini_configured": bool(gemini_key.strip()),
                    }
                )
                return

            if path == "/api/dashboard":
                role = (qs.get("role", ["all"])[0] or "all").strip()
                self._send_json(_build_dashboard_payload(db, role=role))
                return

            if path == "/api/items":
                rtype = qs.get("type", [None])[0]
                status = qs.get("status", [None])[0]
                cat = qs.get("category", [None])[0]
                self._send_json({"items": db.list_items(report_type=rtype, status=status, category=cat)})
                return

            if path.startswith("/uploads/"):
                rel = path[len("/uploads/") :]
                target = (upload_dir / rel).resolve()
                if not str(target).startswith(str(upload_dir.resolve())):
                    self._send_json({"error": "Forbidden"}, HTTPStatus.FORBIDDEN)
                    return
                self._send_file(target)
                return

            if path == "/" or path == "/index.html":
                self._send_file(static_dir / "index.html")
                return

            rel_static = path.lstrip("/")
            target_static = (static_dir / rel_static).resolve()
            if str(target_static).startswith(str(static_dir.resolve())) and target_static.is_file():
                self._send_file(target_static)
                return

            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                body = self._read_json_body()
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": f"Invalid request body: {exc}"}, HTTPStatus.BAD_REQUEST)
                return

            try:
                if path == "/api/items":
                    for req_field in ("report_type", "title", "description"):
                        if not (body.get(req_field) or "").strip():
                            self._send_json({"error": f"Missing required field: {req_field}"}, HTTPStatus.BAD_REQUEST)
                            return
                    if body["report_type"] not in ("lost", "found"):
                        self._send_json({"error": "report_type must be 'lost' or 'found'"}, HTTPStatus.BAD_REQUEST)
                        return

                    image_path_obj: Path | None = None
                    if body.get("image_data_url"):
                        image_path_obj, public_url = _save_data_url_image(
                            body["image_data_url"],
                            body.get("image_filename", ""),
                            upload_dir=upload_dir,
                        )
                        body["image_path"] = public_url

                    if not body.get("event_time"):
                        body["event_time"] = utc_now_iso()

                    result = orchestrator.handle_new_report(
                        body,
                        image_path=image_path_obj,
                        client_features=body.get("client_visual_features"),
                    )
                    self._send_json(result, HTTPStatus.CREATED)
                    return

                if path == "/api/sweep":
                    result = orchestrator.run_autonomous_sweep()
                    self._send_json(result)
                    return

                m_verify = re.fullmatch(r"/api/matches/([^/]+)/verify", path)
                if m_verify:
                    match_id = m_verify.group(1)
                    answers = body.get("answers") or []
                    if not isinstance(answers, list):
                        self._send_json({"error": "answers must be a list"}, HTTPStatus.BAD_REQUEST)
                        return
                    slot = body.get("preferred_slot") or "Today, 2:00 PM - 5:00 PM"
                    result = orchestrator.submit_verification(match_id, [str(a) for a in answers], preferred_slot=slot)
                    self._send_json(result)
                    return

                m_review = re.fullmatch(r"/api/matches/([^/]+)/review", path)
                if m_review:
                    match_id = m_review.group(1)
                    decision = (body.get("decision") or "").strip()
                    if decision.lower() not in {"approve", "approved", "reject", "rejected", "verify", "verified", "decline"}:
                        self._send_json({"error": "decision must be approve or reject"}, HTTPStatus.BAD_REQUEST)
                        return
                    result = orchestrator.staff_review_decision(
                        match_id,
                        decision=decision,
                        staff_note=body.get("staff_note", ""),
                        preferred_slot=body.get("preferred_slot", "Today, 2:00 PM - 5:00 PM"),
                    )
                    self._send_json(result)
                    return

                m_recover = re.fullmatch(r"/api/matches/([^/]+)/recover", path)
                if m_recover:
                    match_id = m_recover.group(1)
                    result = orchestrator.confirm_recovery(match_id, pickup_code=body.get("pickup_code", ""))
                    self._send_json(result)
                    return

                if path == "/api/notifications/read":
                    db.mark_notification_read(body.get("id"))
                    self._send_json({"ok": True})
                    return

                if path == "/api/settings":
                    if "gemini_api_key" in body:
                        db.set_setting("gemini_api_key", str(body["gemini_api_key"]).strip())
                    configured = bool((db.get_setting("gemini_api_key", "") or os.environ.get("GEMINI_API_KEY", "")).strip())
                    self._send_json({"ok": True, "gemini_configured": configured})
                    return

                self._send_json({"error": "Endpoint not found"}, HTTPStatus.NOT_FOUND)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self._send_json({"error": f"Internal error: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    return DetectiveHandler


def create_server(host: str = "127.0.0.1", port: int = 8080, seed: bool = True) -> tuple[ThreadingHTTPServer, Database, AgentOrchestrator]:
    """Initialize DB, optionally seed realistic campus data, and create HTTP server."""
    load_dotenv()
    db = Database()
    orchestrator = AgentOrchestrator(db)
    if seed:
        seed_initial_cases(db, orchestrator)
    handler_cls = make_handler(db, orchestrator)
    server = ThreadingHTTPServer((host, port), handler_cls)
    return server, db, orchestrator


# Top-level Vercel Python Serverless entrypoint (BaseHTTPRequestHandler subclass)
load_dotenv()
_vercel_db = Database()
_vercel_orchestrator = AgentOrchestrator(_vercel_db)
seed_initial_cases(_vercel_db, _vercel_orchestrator)
handler = make_handler(_vercel_db, _vercel_orchestrator)


def main() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8080"))
    server, _, _ = create_server(host=host, port=port, seed=True)
    print(f"The Lost & Found Detective running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Lost & Found Detective...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()