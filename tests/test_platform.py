"""Unit and end-to-end integration tests for The Lost & Found Detective."""

from __future__ import annotations

import base64
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

import app as app_mod
from app import make_handler
from backend.agents import AgentOrchestrator
from backend.db import Database
from backend.image_intel import analyze_image_file, compute_visual_similarity, decode_png_rgb, encode_png_rgb
from backend.nlp_matcher import (
    compute_semantic_similarity,
    compute_spatial_similarity,
    compute_temporal_similarity,
    redact_sensitive_text,
)
from backend.seed_data import _render_backpack, _render_wallet, seed_initial_cases


class ImageIntelligenceTests(unittest.TestCase):
    def test_png_roundtrip_and_visual_similarity(self) -> None:
        blue_bp_1 = _render_backpack((30, 58, 120), (24, 42, 86), (235, 240, 248), shift=-3)
        blue_bp_2 = _render_backpack((34, 64, 126), (28, 48, 92), (225, 232, 240), shift=4)
        tan_wallet = _render_wallet((168, 112, 66), (212, 166, 118), (240, 238, 234), shift=0)

        decoded = decode_png_rgb(blue_bp_1)
        self.assertIsNotNone(decoded)
        w, h, px = decoded  # type: ignore[misc]
        self.assertEqual((w, h), (160, 120))
        self.assertEqual(len(px), 160 * 120)

        with tempfile.TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "bp1.png"
            p2 = Path(tmp) / "bp2.png"
            pw = Path(tmp) / "wallet.png"
            p1.write_bytes(blue_bp_1)
            p2.write_bytes(blue_bp_2)
            pw.write_bytes(tan_wallet)

            f1 = analyze_image_file(p1)
            f2 = analyze_image_file(p2)
            fw = analyze_image_file(pw)

            self.assertTrue(f1["has_image"])
            self.assertIn(f1["primary_color"], {"Navy", "Blue"})
            sim_same, _ = compute_visual_similarity(f1, f2)
            sim_diff, _ = compute_visual_similarity(f1, fw)
            self.assertGreater(sim_same, 0.70)
            self.assertGreater(sim_same, sim_diff + 0.15)


class NLPMatcherTests(unittest.TestCase):
    def test_privacy_redaction_and_matching(self) -> None:
        redacted, changed = redact_sensitive_text("Student ID 202648291 lost near Robotics Lab")
        self.assertTrue(changed)
        self.assertNotIn("202648291", redacted)
        self.assertTrue(redacted.endswith("91 lost near Robotics Lab"))

        lost = {
            "title": "Black Apple AirPods Pro Case",
            "description": "Lost matte black wireless earbuds case near cafeteria",
            "category": "Electronics",
        }
        found = {
            "title": "Matte Black Wireless Earbuds in Charging Case",
            "description": "Found black Apple AirPods charging case at Student Union",
            "category": "Electronics",
        }
        sem_score, reasons = compute_semantic_similarity(lost, found)
        self.assertGreater(sem_score, 0.60)
        self.assertTrue(len(reasons) >= 2)

        sp_same, _ = compute_spatial_similarity("student_union", "student_union")
        sp_far, _ = compute_spatial_similarity("sports_arena", "science_wing")
        self.assertGreater(sp_same, 0.90)
        self.assertLess(sp_far, 0.50)

        now = datetime.now(timezone.utc)
        t_good, _ = compute_temporal_similarity((now - timedelta(hours=5)).isoformat(), (now - timedelta(hours=3)).isoformat())
        t_bad, _ = compute_temporal_similarity((now - timedelta(hours=2)).isoformat(), (now - timedelta(hours=24)).isoformat())
        self.assertGreater(t_good, 0.90)
        self.assertLess(t_bad, 0.30)


class MultiAgentWorkflowTests(unittest.TestCase):
    def test_end_to_end_agent_pipeline_and_http_api(self) -> None:
        os.environ["DETECTIVE_QUIET"] = "1"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db = Database(tmp_path / "test.db")
            orchestrator = AgentOrchestrator(db)
            upload_dir = tmp_path / "uploads"
            upload_dir.mkdir(parents=True, exist_ok=True)

            seed_initial_cases(db, orchestrator)
            self.assertGreaterEqual(db.count_items(), 10)
            self.assertGreaterEqual(len(db.list_matches()), 4)

            handler = make_handler(db, orchestrator, upload_dir=upload_dir)
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()

            try:
                base_url = f"http://127.0.0.1:{port}"

                # 1. Health check
                with urllib.request.urlopen(f"{base_url}/api/health") as r:
                    health = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(health["ok"])

                # 2. Submit a new Lost item + matching Found item via HTTP POST /api/items
                now = datetime.now(timezone.utc)
                png_bytes = _render_wallet((118, 74, 46), (190, 150, 100), (236, 236, 236))
                data_url = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")

                lost_payload = {
                    "report_type": "lost",
                    "title": "Fossil Dark Brown Leather Cardholder",
                    "description": "Lost my dark brown Fossil leather wallet near Engineering Block A.",
                    "private_details": "Contains gym membership card and debit card ending 9042.",
                    "category": "Wallet & Cash",
                    "location_id": "engineering_block",
                    "location_detail": "Eng Block Lobby Sofa",
                    "event_time": (now - timedelta(hours=2)).isoformat(),
                    "reporter_name": "Test Owner",
                    "reporter_contact": "owner@campus.edu",
                    "image_data_url": data_url,
                    "image_filename": "lost_wallet.png",
                }
                req1 = urllib.request.Request(
                    f"{base_url}/api/items",
                    data=json.dumps(lost_payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req1) as r1:
                    res1 = json.loads(r1.read().decode("utf-8"))
                    lost_id = res1["item"]["id"]

                found_payload = {
                    "report_type": "found",
                    "title": "Brown Fossil Leather Wallet",
                    "description": "Found a dark brown Fossil leather cardholder on the Eng Block A lobby sofa.",
                    "private_details": "Inside: campus gym pass and Visa debit ending 9042.",
                    "category": "Wallet & Cash",
                    "location_id": "engineering_block",
                    "location_detail": "Lobby Sofa",
                    "event_time": (now - timedelta(hours=1)).isoformat(),
                    "reporter_name": "Test Finder",
                    "reporter_contact": "finder@campus.edu",
                    "image_data_url": data_url,
                    "image_filename": "found_wallet.png",
                }
                req2 = urllib.request.Request(
                    f"{base_url}/api/items",
                    data=json.dumps(found_payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req2) as r2:
                    res2 = json.loads(r2.read().decode("utf-8"))
                    matches = res2["matches_discovered"]
                    target_match = next(
                        (m for m in matches if m["lost_item_id"] == lost_id), None
                    )
                    self.assertIsNotNone(target_match)
                    assert target_match is not None
                    self.assertGreater(target_match["overall_score"], 0.80)
                    match_id = target_match["id"]

                # 3. Verify private_details are NOT leaked in public dashboard
                with urllib.request.urlopen(f"{base_url}/api/dashboard") as rd:
                    dash = json.loads(rd.read().decode("utf-8"))
                    for it in dash["items"]:
                        self.assertEqual(it["private_details"], "")

                # 4. Wrong answer attempt -> REJECTED
                bad_req = urllib.request.Request(
                    f"{base_url}/api/matches/{match_id}/verify",
                    data=json.dumps({"answers": ["red umbrella", "unknown", "sports gym"]}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(bad_req) as rb:
                    bad_res = json.loads(rb.read().decode("utf-8"))
                    self.assertEqual(bad_res["match"]["status"], "REJECTED")

                # 5. Correct answer attempt -> VERIFIED & HANDOFF_SCHEDULED
                good_req = urllib.request.Request(
                    f"{base_url}/api/matches/{match_id}/verify",
                    data=json.dumps(
                        {
                            "answers": [
                                "Campus gym pass and Visa debit card ending 9042",
                                "Dark brown Fossil leather cardholder",
                                "Engineering Block A lobby sofa",
                            ]
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(good_req) as rg:
                    good_res = json.loads(rg.read().decode("utf-8"))
                    self.assertEqual(good_res["match"]["status"], "HANDOFF_SCHEDULED")
                    pickup_code = good_res["match"]["handoff_code"]
                    self.assertTrue(pickup_code.startswith("RCV-"))

                # 6. Complete recovery with pickup code
                rec_req = urllib.request.Request(
                    f"{base_url}/api/matches/{match_id}/recover",
                    data=json.dumps({"pickup_code": pickup_code}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(rec_req) as rr:
                    rec_res = json.loads(rr.read().decode("utf-8"))
                    self.assertEqual(rec_res["match"]["status"], "RECOVERED")
                    self.assertEqual(db.get_item(lost_id)["status"], "RECOVERED")  # type: ignore[index]
            finally:
                server.shutdown()
                server.server_close()

    def test_security_headers_path_traversal_and_magic_bytes(self) -> None:
        os.environ["DETECTIVE_QUIET"] = "1"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db = Database(tmp_path / "sec.db")
            orchestrator = AgentOrchestrator(db)
            upload_dir = tmp_path / "uploads"
            upload_dir.mkdir(parents=True, exist_ok=True)

            handler = make_handler(db, orchestrator, upload_dir=upload_dir)
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                base_url = f"http://127.0.0.1:{port}"
                with urllib.request.urlopen(f"{base_url}/api/health") as resp:
                    self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
                    self.assertIn("default-src 'self'", resp.headers.get("Content-Security-Policy", ""))

                # Fake PNG (HTML payload) must be rejected
                fake_b64 = base64.b64encode(b"<script>alert(1)</script>").decode("ascii")
                bad_img_payload = {
                    "report_type": "lost",
                    "title": "Test Item",
                    "description": "Test description",
                    "location_id": "central_library",
                    "image_data_url": f"data:image/png;base64,{fake_b64}",
                    "image_filename": "evil.png",
                }
                req = urllib.request.Request(
                    f"{base_url}/api/items",
                    data=json.dumps(bad_img_payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req)
                self.assertEqual(ctx.exception.code, 400)

                # Oversized title must be rejected
                long_payload = {
                    "report_type": "lost",
                    "title": "A" * 200,
                    "description": "Valid description",
                }
                req_long = urllib.request.Request(
                    f"{base_url}/api/items",
                    data=json.dumps(long_payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx2:
                    urllib.request.urlopen(req_long)
                self.assertEqual(ctx2.exception.code, 400)

                # Path traversal must never expose files outside uploads
                with self.assertRaises(urllib.error.HTTPError) as ctx3:
                    urllib.request.urlopen(f"{base_url}/uploads/..%2Fapp.py")
                self.assertIn(ctx3.exception.code, (403, 404))
            finally:
                server.shutdown()
                server.server_close()

    def test_verification_lockout_staff_review_and_text_only_matching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "wf.db")
            orchestrator = AgentOrchestrator(db)
            now = datetime.now(timezone.utc)

            # Text-only matching (no images)
            r_lost = orchestrator.handle_new_report(
                {
                    "report_type": "lost",
                    "title": "Black Casio Scientific Calculator",
                    "description": "Left my black Casio fx-991EX calculator in Lecture Hall 2.",
                    "private_details": "Sticker with initials M.R. on back cover.",
                    "category": "Electronics",
                    "location_id": "lecture_complex",
                    "event_time": (now - timedelta(hours=3)).isoformat(),
                    "reporter_name": "Mira",
                    "reporter_contact": "mira@campus.edu",
                }
            )
            r_found = orchestrator.handle_new_report(
                {
                    "report_type": "found",
                    "title": "Casio Black Calculator Found",
                    "description": "Found a black Casio scientific calculator in Lecture Hall Complex.",
                    "private_details": "Back cover has sticker with initials M.R.",
                    "category": "Electronics",
                    "location_id": "lecture_complex",
                    "event_time": (now - timedelta(hours=1)).isoformat(),
                    "reporter_name": "Custodian",
                    "reporter_contact": "lhc@campus.edu",
                }
            )
            self.assertEqual(len(r_found["matches_discovered"]), 1)
            match_id = r_found["matches_discovered"][0]["id"]
            self.assertEqual(r_lost["item"]["status"], "OPEN")

            # 3 failed attempts trigger lockout
            for _ in range(3):
                res = orchestrator.submit_verification(match_id, ["wrong", "wrong", "gym"])
                self.assertEqual(res["match"]["status"], "REJECTED")
            with self.assertRaises(ValueError):
                orchestrator.submit_verification(match_id, ["M.R.", "Casio", "Lecture Hall"])

            # Staff override approval still unlocks handoff
            approved = orchestrator.staff_review_decision(match_id, "approve", "Checked student ID in person")
            self.assertEqual(approved["match"]["status"], "HANDOFF_SCHEDULED")
            self.assertTrue(approved["match"]["handoff_code"].startswith("RCV-"))

    def test_large_png_downsampling_and_wsgi_entrypoint(self) -> None:
        # Large 320x240 PNG downsampled on-the-fly
        w, h = 320, 240
        pixels = [(40, 120, 200)] * (w * h)
        big_png = encode_png_rgb(w, h, pixels)
        sampled = decode_png_rgb(big_png, max_sample_dim=64)
        self.assertIsNotNone(sampled)
        sw, sh, spx = sampled  # type: ignore[misc]
        self.assertLessEqual(sw, 64)
        self.assertLessEqual(sh, 64)
        self.assertEqual(len(spx), sw * sh)

        # WSGI app & application entrypoints
        def call_wsgi(method: str, path: str, body: bytes = b"") -> tuple[str, dict[str, str], bytes]:
            captured: dict[str, Any] = {}

            def start_response(status: str, headers: list[tuple[str, str]]) -> None:
                captured["status"] = status
                captured["headers"] = dict(headers)

            env = {
                "REQUEST_METHOD": method,
                "PATH_INFO": path,
                "QUERY_STRING": "",
                "CONTENT_LENGTH": str(len(body)),
                "wsgi.input": io.BytesIO(body),
            }
            chunks = list(app_mod.app(env, start_response))
            return captured["status"], captured["headers"], b"".join(chunks)

        self.assertIs(app_mod.application, app_mod.app)
        st, hdrs, body = call_wsgi("GET", "/api/health")
        self.assertTrue(st.startswith("200"))
        self.assertEqual(hdrs.get("X-Frame-Options"), "DENY")
        self.assertTrue(json.loads(body)["ok"])

        st_404, _, _ = call_wsgi("GET", "/api/unknown")
        self.assertTrue(st_404.startswith("404"))

        st_405, _, _ = call_wsgi("DELETE", "/api/health")
        self.assertTrue(st_405.startswith("405"))


if __name__ == "__main__":
    unittest.main()
