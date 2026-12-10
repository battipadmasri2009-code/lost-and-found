"""Main HTTP server, WSGI app (Vercel entrypoint), & REST API for The Lost & Found Detective."""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import parse_qs, urlparse

from backend.agents import AgentOrchestrator
from backend.config import BASE_DIR, CAMPUS_LOCATIONS, CATEGORIES, STATIC_DIR, UPLOAD_DIR
from backend.db import Database, utc_now_iso
from backend.seed_data import seed_initial_cases

MAX_UPLOAD_BYTES = 8 * 1024 * 1024  # 8 MB

SECURITY_HEADERS: list[tuple[str, str]] = [
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "strict-origin-when-cross-origin"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
    (
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; frame-ancestors 'none'",
    ),
]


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


def _has_valid_image_magic(raw: bytes, ext: str) -> bool:
    """Verify file magic bytes match an allowed raster image format."""
    if ext == "png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == "jpg":
        return raw.startswith(b"\xff\xd8\xff")
    if ext == "webp":
        return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    if ext == "gif":
        return raw.startswith((b"GIF87a", b"GIF89a"))
    return False


def _save_data_url_image(data_url: str, filename_hint: str = "", upload_dir: Path = UPLOAD_DIR) -> tuple[Path, str]:
    upload_dir.mkdir(parents=True, exist_ok=True)
    header, _, b64_part = data_url.partition(",")
    if not b64_part:
        raise ValueError("Invalid image data URL")
    ext = "png"
    if "image/jpeg" in header or filename_hint.lower().endswith((".jpg", ".jpeg")):
        ext = "jpg"
    elif "image/webp" in header or filename_hint.lower().endswith(".webp"):
        ext = "webp"
    elif "image/gif" in header or filename_hint.lower().endswith(".gif"):
        ext = "gif"
    try:
        raw = base64.b64decode(b64_part, validate=True)
    except Exception as exc:
        raise ValueError("Malformed base64 image payload") from exc
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError("Image exceeds 8 MB limit")
    if not _has_valid_image_magic(raw, ext):
        raise ValueError("Invalid or unsupported image file signature")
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


def _json_response(payload: Any, status: int = HTTPStatus.OK) -> tuple[int, str, bytes]:
    return status, "application/json; charset=utf-8", json.dumps(payload).encode("utf-8")


def _file_response(file_path: Path) -> tuple[int, str, bytes]:
    if not file_path.exists() or not file_path.is_file():
        return _json_response({"error": "File not found"}, HTTPStatus.NOT_FOUND)
    mime, _ = mimetypes.guess_type(str(file_path))
    return HTTPStatus.OK, mime or "application/octet-stream", file_path.read_bytes()


def _handle_request(
    method: str,
    raw_path: str,
    raw_body: bytes,
    db: Database,
    orchestrator: AgentOrchestrator,
    static_dir: Path = STATIC_DIR,
    upload_dir: Path = UPLOAD_DIR,
) -> tuple[int, str, bytes]:
    parsed = urlparse(raw_path)
    path = parsed.path
    qs = parse_qs(parsed.query)

    if method == "GET":
        if path == "/api/health":
            gemini_key = db.get_setting("gemini_api_key", "") or os.environ.get("GEMINI_API_KEY", "")
            return _json_response(
                {
                    "ok": True,
                    "items": db.count_items(),
                    "matches": len(db.list_matches()),
                    "gemini_configured": bool(gemini_key.strip()),
                }
            )

        if path == "/api/meta":
            gemini_key = db.get_setting("gemini_api_key", "") or os.environ.get("GEMINI_API_KEY", "")
            return _json_response(
                {
                    "locations": CAMPUS_LOCATIONS,
                    "categories": CATEGORIES,
                    "gemini_configured": bool(gemini_key.strip()),
                }
            )

        if path == "/api/dashboard":
            role = (qs.get("role", ["all"])[0] or "all").strip()
            return _json_response(_build_dashboard_payload(db, role=role))

        if path == "/api/items":
            rtype = qs.get("type", [None])[0]
            status = qs.get("status", [None])[0]
            cat = qs.get("category", [None])[0]
            return _json_response({"items": db.list_items(report_type=rtype, status=status, category=cat)})

        if path.startswith("/uploads/"):
            rel = path[len("/uploads/") :]
            target = (upload_dir / rel).resolve()
            if not str(target).startswith(str(upload_dir.resolve())):
                return _json_response({"error": "Forbidden"}, HTTPStatus.FORBIDDEN)
            if not target.is_file():
                # Fallback to bundled seeded uploads when UPLOAD_DIR is /tmp/uploads on serverless
                bundled_dir = (BASE_DIR / "uploads").resolve()
                bundled_target = (bundled_dir / rel).resolve()
                if str(bundled_target).startswith(str(bundled_dir)) and bundled_target.is_file():
                    target = bundled_target
            return _file_response(target)

        if path == "/" or path == "/index.html":
            return _file_response(static_dir / "index.html")

        rel_static = path.lstrip("/")
        target_static = (static_dir / rel_static).resolve()
        if str(target_static).startswith(str(static_dir.resolve())) and target_static.is_file():
            return _file_response(target_static)

        return _json_response({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    if method == "POST":
        try:
            if len(raw_body) > MAX_UPLOAD_BYTES * 2:
                return _json_response({"error": "Payload too large"}, HTTPStatus.BAD_REQUEST)
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except (ValueError, json.JSONDecodeError) as exc:
            return _json_response({"error": f"Invalid request body: {exc}"}, HTTPStatus.BAD_REQUEST)

        try:
            if path == "/api/items":
                for req_field in ("report_type", "title", "description"):
                    if not (body.get(req_field) or "").strip():
                        return _json_response({"error": f"Missing required field: {req_field}"}, HTTPStatus.BAD_REQUEST)
                if body["report_type"] not in ("lost", "found"):
                    return _json_response({"error": "report_type must be 'lost' or 'found'"}, HTTPStatus.BAD_REQUEST)
                if len(str(body.get("title", ""))) > 160:
                    return _json_response({"error": "title must be 160 characters or fewer"}, HTTPStatus.BAD_REQUEST)
                if len(str(body.get("description", ""))) > 2000:
                    return _json_response({"error": "description must be 2000 characters or fewer"}, HTTPStatus.BAD_REQUEST)
                if len(str(body.get("private_details", ""))) > 1000:
                    return _json_response({"error": "private_details must be 1000 characters or fewer"}, HTTPStatus.BAD_REQUEST)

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
                return _json_response(result, HTTPStatus.CREATED)

            if path == "/api/sweep":
                return _json_response(orchestrator.run_autonomous_sweep())

            m_verify = re.fullmatch(r"/api/matches/([^/]+)/verify", path)
            if m_verify:
                match_id = m_verify.group(1)
                answers = body.get("answers") or []
                if not isinstance(answers, list) or len(answers) > 5:
                    return _json_response({"error": "answers must be a list of at most 5 items"}, HTTPStatus.BAD_REQUEST)
                if any(len(str(a)) > 500 for a in answers):
                    return _json_response({"error": "each answer must be 500 characters or fewer"}, HTTPStatus.BAD_REQUEST)
                slot = str(body.get("preferred_slot") or "Today, 2:00 PM - 5:00 PM")[:80]
                return _json_response(
                    orchestrator.submit_verification(match_id, [str(a) for a in answers], preferred_slot=slot)
                )

            m_review = re.fullmatch(r"/api/matches/([^/]+)/review", path)
            if m_review:
                match_id = m_review.group(1)
                decision = (body.get("decision") or "").strip()
                if decision.lower() not in {"approve", "approved", "reject", "rejected", "verify", "verified", "decline"}:
                    return _json_response({"error": "decision must be approve or reject"}, HTTPStatus.BAD_REQUEST)
                return _json_response(
                    orchestrator.staff_review_decision(
                        match_id,
                        decision=decision,
                        staff_note=body.get("staff_note", ""),
                        preferred_slot=body.get("preferred_slot", "Today, 2:00 PM - 5:00 PM"),
                    )
                )

            m_recover = re.fullmatch(r"/api/matches/([^/]+)/recover", path)
            if m_recover:
                match_id = m_recover.group(1)
                return _json_response(
                    orchestrator.confirm_recovery(match_id, pickup_code=body.get("pickup_code", ""))
                )

            if path == "/api/notifications/read":
                db.mark_notification_read(body.get("id"))
                return _json_response({"ok": True})

            if path == "/api/settings":
                if "gemini_api_key" in body:
                    db.set_setting("gemini_api_key", str(body["gemini_api_key"]).strip())
                configured = bool((db.get_setting("gemini_api_key", "") or os.environ.get("GEMINI_API_KEY", "")).strip())
                return _json_response({"ok": True, "gemini_configured": configured})

            return _json_response({"error": "Endpoint not found"}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            return _json_response({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            return _json_response({"error": f"Internal error: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    return _json_response({"error": "Method not allowed"}, HTTPStatus.METHOD_NOT_ALLOWED)


def make_handler(
    db: Database,
    orchestrator: AgentOrchestrator,
    static_dir: Path = STATIC_DIR,
    upload_dir: Path = UPLOAD_DIR,
):
    """Build a BaseHTTPRequestHandler class bound to the provided Database and AgentOrchestrator."""

    class DetectiveHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            if os.environ.get("DETECTIVE_QUIET") != "1":
                super().log_message(format, *args)

        def _dispatch(self, method: str) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw_body = self.rfile.read(length) if length > 0 else b""
            status, content_type, body = _handle_request(
                method=method,
                raw_path=self.path,
                raw_body=raw_body,
                db=db,
                orchestrator=orchestrator,
                static_dir=static_dir,
                upload_dir=upload_dir,
            )
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for hk, hv in SECURITY_HEADERS:
                self.send_header(hk, hv)
            if content_type.startswith("application/json"):
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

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


# Top-level Vercel Python WSGI entrypoint
load_dotenv()
_vercel_db = Database()
_vercel_orchestrator = AgentOrchestrator(_vercel_db)
seed_initial_cases(_vercel_db, _vercel_orchestrator)


def _wsgi_app(environ: dict[str, Any], start_response: Callable[..., Any]) -> Iterable[bytes]:
    """WSGI application entrypoint for Vercel Python runtime."""
    method = environ.get("REQUEST_METHOD", "GET").upper()
    path = environ.get("PATH_INFO", "/")
    query = environ.get("QUERY_STRING", "")
    raw_path = f"{path}?{query}" if query else path

    length = int(environ.get("CONTENT_LENGTH") or 0)
    raw_body = environ["wsgi.input"].read(length) if length > 0 and "wsgi.input" in environ else b""

    status_code, content_type, body = _handle_request(
        method=method,
        raw_path=raw_path,
        raw_body=raw_body,
        db=_vercel_db,
        orchestrator=_vercel_orchestrator,
        static_dir=STATIC_DIR,
        upload_dir=UPLOAD_DIR,
    )
    reason = HTTPStatus(status_code).phrase
    headers = [
        ("Content-Type", content_type),
        ("Content-Length", str(len(body))),
        *SECURITY_HEADERS,
    ]
    if content_type.startswith("application/json"):
        headers.append(("Cache-Control", "no-store"))
    start_response(f"{status_code} {reason}", headers)
    return [body]


app = _wsgi_app
application = _wsgi_app


class handler(BaseHTTPRequestHandler):
    """Explicit BaseHTTPRequestHandler entrypoint for Vercel zero-config Python."""

    protocol_version = "HTTP/1.1"

    def _dispatch(self, method: str) -> None:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw_body = self.rfile.read(length) if length > 0 else b""
        status, content_type, body = _handle_request(
            method=method,
            raw_path=self.path,
            raw_body=raw_body,
            db=_vercel_db,
            orchestrator=_vercel_orchestrator,
            static_dir=STATIC_DIR,
            upload_dir=UPLOAD_DIR,
        )
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if content_type.startswith("application/json"):
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")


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
