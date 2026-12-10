"""Coordinated 5-agent workflow for The Lost & Found Detective."""

from __future__ import annotations

import json
import os
import re
import secrets
import string
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from backend.config import (
    CAMPUS_LOCATIONS,
    DEFAULT_GEMINI_MODEL,
    HIGH_CONFIDENCE_THRESHOLD,
    MATCH_THRESHOLD,
    MATCH_WEIGHTS,
    MEDIUM_CONFIDENCE_THRESHOLD,
    TEXT_ONLY_WEIGHTS,
    VERIFICATION_PASS_THRESHOLD,
    VERIFICATION_REVIEW_THRESHOLD,
)
from backend.db import Database, short_id
from backend.image_intel import analyze_image_file, compute_visual_similarity
from backend.nlp_matcher import (
    canonical_tokens,
    compute_semantic_similarity,
    compute_spatial_similarity,
    compute_temporal_similarity,
    extract_attributes,
    redact_sensitive_text,
    resolve_location,
    tokenize,
)

ACTIVE_ITEM_STATUSES = {"OPEN", "MATCH_DETECTED", "VERIFICATION_PENDING"}


class IntakeVisionAgent:
    """Agent 1: Parses multimodal intake (photo + text), extracts attributes, and enforces privacy."""

    name = "IntakeVisionAgent"

    def __init__(self, db: Database) -> None:
        self.db = db

    def process_submission(
        self,
        workflow_id: str,
        payload: dict[str, Any],
        image_path: Path | None = None,
        client_features: dict[str, Any] | None = None,
        gemini_api_key: str = "",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        title = (payload.get("title") or "").strip()
        raw_desc = (payload.get("description") or "").strip()
        private_details = (payload.get("private_details") or "").strip()
        location_id = resolve_location(payload.get("location_id") or payload.get("location_detail") or "")

        visual_features = analyze_image_file(
            image_path,
            client_features=client_features,
            gemini_api_key=gemini_api_key,
            description_hint=f"{title}. {raw_desc}",
        )
        public_desc, was_redacted = redact_sensitive_text(raw_desc)
        if was_redacted and raw_desc not in private_details:
            private_details = f"{private_details}; Original reported detail: {raw_desc}".strip("; ")

        attrs = extract_attributes(
            title=title,
            description=public_desc,
            category=payload.get("category", ""),
            visual_features=visual_features,
        )
        attrs["was_redacted"] = was_redacted

        item_record = self.db.create_item(
            {
                "id": payload.get("id"),
                "report_type": payload["report_type"],
                "title": title,
                "description": public_desc,
                "private_details": private_details,
                "category": attrs["category"],
                "location_id": location_id,
                "location_detail": (payload.get("location_detail") or "").strip(),
                "event_time": payload["event_time"],
                "reporter_name": (payload.get("reporter_name") or "Campus Member").strip(),
                "reporter_contact": (payload.get("reporter_contact") or "campus@edu.local").strip(),
                "reporter_role": payload.get("reporter_role", "student"),
                "image_path": payload.get("image_path", ""),
                "visual_features": visual_features,
                "extracted_attrs": attrs,
                "status": "OPEN",
            }
        )

        elapsed = int((time.perf_counter() - t0) * 1000)
        color_names = [c["name"] for c in visual_features.get("dominant_colors", [])]
        self.db.log_agent_event(
            workflow_id=workflow_id,
            agent_name=self.name,
            action="INGEST_AND_ANALYZE",
            summary=(
                f"Indexed {item_record['report_type'].upper()} item '{item_record['title']}' "
                f"({item_record['category']}) at {CAMPUS_LOCATIONS[location_id]['name']}."
            ),
            details={
                "item_id": item_record["id"],
                "category": item_record["category"],
                "colors": color_names or attrs.get("colors", []),
                "brands": attrs.get("brands", []),
                "has_image": bool(visual_features.get("has_image")),
                "privacy_redacted": was_redacted,
            },
            duration_ms=elapsed,
        )
        return item_record


class DetectiveMatcherAgent:
    """Agent 2: Cross-references Lost and Found items across visual, semantic, spatial & temporal signals."""

    name = "DetectiveMatcherAgent"

    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def score_pair(lost_item: dict[str, Any], found_item: dict[str, Any]) -> dict[str, Any]:
        vis_a = lost_item.get("visual_features") or {}
        vis_b = found_item.get("visual_features") or {}
        both_have_images = bool(vis_a.get("has_image") and vis_b.get("has_image"))

        visual_score, vis_reasons = compute_visual_similarity(vis_a, vis_b) if both_have_images else (0.0, [])
        semantic_score, sem_reasons = compute_semantic_similarity(lost_item, found_item)
        spatial_score, spatial_reason = compute_spatial_similarity(
            lost_item["location_id"],
            found_item["location_id"],
            lost_item.get("location_detail", ""),
            found_item.get("location_detail", ""),
        )
        temporal_score, temporal_reason = compute_temporal_similarity(
            lost_item["event_time"], found_item["event_time"]
        )

        weights = MATCH_WEIGHTS if both_have_images else TEXT_ONLY_WEIGHTS
        overall = (
            weights["visual"] * visual_score
            + weights["semantic"] * semantic_score
            + weights["spatial"] * spatial_score
            + weights["temporal"] * temporal_score
        )
        # Prevent incompatible categories/descriptions from triggering false matches
        if semantic_score < 0.25:
            overall *= 0.55
        overall = round(max(0.0, min(1.0, overall)), 4)

        if overall >= HIGH_CONFIDENCE_THRESHOLD:
            tier = "HIGH"
        elif overall >= MEDIUM_CONFIDENCE_THRESHOLD:
            tier = "MEDIUM"
        else:
            tier = "LOW"

        rationale = vis_reasons + sem_reasons + [spatial_reason, temporal_reason]
        return {
            "lost_item_id": lost_item["id"],
            "found_item_id": found_item["id"],
            "overall_score": overall,
            "visual_score": round(visual_score, 4),
            "semantic_score": round(semantic_score, 4),
            "spatial_score": round(spatial_score, 4),
            "temporal_score": round(temporal_score, 4),
            "confidence_tier": tier,
            "rationale": rationale,
        }

    def scan_for_item(self, workflow_id: str, target_item: dict[str, Any]) -> list[tuple[dict[str, Any], bool]]:
        t0 = time.perf_counter()
        target_priv = self.db.get_item(target_item["id"], include_private=True) or target_item
        opposite_type = "found" if target_priv["report_type"] == "lost" else "lost"
        candidates = [
            it
            for it in self.db.list_items(report_type=opposite_type, include_private=True)
            if it["status"] in ACTIVE_ITEM_STATUSES
        ]

        discovered: list[tuple[dict[str, Any], bool]] = []
        for cand in candidates:
            lost_item = target_priv if target_priv["report_type"] == "lost" else cand
            found_item = cand if target_priv["report_type"] == "lost" else target_priv
            scored = self.score_pair(lost_item, found_item)
            if scored["overall_score"] >= MATCH_THRESHOLD:
                saved, is_new = self.db.upsert_match(scored)
                discovered.append((saved, is_new))
                if lost_item["status"] == "OPEN":
                    self.db.update_item(lost_item["id"], {"status": "MATCH_DETECTED"})
                if found_item["status"] == "OPEN":
                    self.db.update_item(found_item["id"], {"status": "MATCH_DETECTED"})

        elapsed = int((time.perf_counter() - t0) * 1000)
        self.db.log_agent_event(
            workflow_id=workflow_id,
            agent_name=self.name,
            action="CROSS_REFERENCE_SCAN",
            summary=(
                f"Evaluated {len(candidates)} {opposite_type} reports against '{target_priv['title']}'; "
                f"identified {len(discovered)} match candidate(s)."
            ),
            details={
                "target_item_id": target_priv["id"],
                "candidates_scanned": len(candidates),
                "matches_found": [m["id"] for m, _ in discovered],
            },
            duration_ms=elapsed,
        )
        return discovered

    def full_sweep(self, workflow_id: str) -> list[tuple[dict[str, Any], bool]]:
        t0 = time.perf_counter()
        lost_items = [
            it for it in self.db.list_items(report_type="lost", include_private=True)
            if it["status"] in ACTIVE_ITEM_STATUSES
        ]
        found_items = [
            it for it in self.db.list_items(report_type="found", include_private=True)
            if it["status"] in ACTIVE_ITEM_STATUSES
        ]
        discovered: list[tuple[dict[str, Any], bool]] = []
        for lost_item in lost_items:
            for found_item in found_items:
                scored = self.score_pair(lost_item, found_item)
                if scored["overall_score"] >= MATCH_THRESHOLD:
                    saved, is_new = self.db.upsert_match(scored)
                    discovered.append((saved, is_new))
                    if lost_item["status"] == "OPEN":
                        self.db.update_item(lost_item["id"], {"status": "MATCH_DETECTED"})
                    if found_item["status"] == "OPEN":
                        self.db.update_item(found_item["id"], {"status": "MATCH_DETECTED"})

        elapsed = int((time.perf_counter() - t0) * 1000)
        self.db.log_agent_event(
            workflow_id=workflow_id,
            agent_name=self.name,
            action="AUTONOMOUS_SWEEP",
            summary=(
                f"Swept {len(lost_items)} lost x {len(found_items)} found active items; "
                f"tracked {len(discovered)} candidate match(es)."
            ),
            details={
                "lost_count": len(lost_items),
                "found_count": len(found_items),
                "matches_active": len(discovered),
            },
            duration_ms=elapsed,
        )
        return discovered


class OwnershipVerifierAgent:
    """Agent 3: Generates non-public verification questions and evaluates claimant proof."""

    name = "OwnershipVerifierAgent"

    def __init__(self, db: Database) -> None:
        self.db = db

    def generate_questions(
        self,
        workflow_id: str,
        match: dict[str, Any],
        gemini_api_key: str = "",
    ) -> list[dict[str, Any]]:
        t0 = time.perf_counter()
        found_item = self.db.get_item(match["found_item_id"], include_private=True)
        lost_item = self.db.get_item(match["lost_item_id"], include_private=True)
        if not found_item or not lost_item:
            return []

        if match.get("verification_questions"):
            return match["verification_questions"]

        private_text = (found_item.get("private_details") or "").strip()
        category = found_item.get("category", "Other")
        loc_name = CAMPUS_LOCATIONS.get(found_item["location_id"], {}).get("name", "Campus")

        # Try optional Gemini generation if API key configured
        api_key = (gemini_api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
        questions: list[dict[str, Any]] = []
        if api_key and private_text:
            questions = self._generate_with_gemini(found_item, lost_item, api_key)

        if not questions:
            questions = self._generate_rule_based_questions(found_item, private_text, category, loc_name)

        self.db.update_match(
            match["id"],
            {
                "verification_questions": questions,
                "status": "CHALLENGE_SENT" if match["status"] == "DETECTED" else match["status"],
            },
        )
        self.db.update_item(lost_item["id"], {"status": "VERIFICATION_PENDING"})

        elapsed = int((time.perf_counter() - t0) * 1000)
        self.db.log_agent_event(
            workflow_id=workflow_id,
            agent_name=self.name,
            action="GENERATE_CHALLENGE",
            summary=f"Generated {len(questions)} ownership challenge questions for {match['id']}.",
            details={
                "match_id": match["id"],
                "question_count": len(questions),
                "category": category,
            },
            duration_ms=elapsed,
        )
        return questions

    @staticmethod
    def _extract_expected_keywords(text: str) -> list[str]:
        tokens = tokenize(text)
        # Keep numbers/codes too (e.g. last 4 digits, room numbers)
        nums = re.findall(r"\b\d{2,6}\b", text)
        combined = list(dict.fromkeys(tokens + nums))
        return combined[:10]

    def _generate_rule_based_questions(
        self,
        found_item: dict[str, Any],
        private_text: str,
        category: str,
        loc_name: str,
    ) -> list[dict[str, Any]]:
        clauses = [c.strip() for c in re.split(r"[.;|\n]+", private_text) if c.strip()]
        questions: list[dict[str, Any]] = []

        # Question 1: Derived directly from hidden private details if available
        if clauses:
            c0 = clauses[0]
            prompt_map = {
                "ID Card & Documents": "To verify this ID/document, confirm the specific identifier, last 4 digits, or issuing department printed on it:",
                "Wallet & Cash": "Name two cards, documents, or distinctive items stored inside the wallet/cardholder:",
                "Electronics": "Describe a hidden/non-public identifier on the device (e.g. lock-screen wallpaper, sticker text, engraving, or last 4 serial digits):",
                "Bags & Apparel": "Name an item kept inside an interior/zippered pocket or describe any attached tag/keychain:",
                "Books & Notes": "What handwritten note, bookmark, sticker, or name/course code appears inside the front cover?",
                "Keys & Access": "Describe the exact keychain charm, tag label, or number/type of keys on the ring:",
                "Personal Accessories": "Mention a specific scratch, engraving, case lining, or brand detail not visible in general listings:",
            }
            q1_prompt = prompt_map.get(
                category,
                "Provide a specific hidden detail or item content that only the true owner would know:",
            )
            questions.append(
                {
                    "id": "Q1",
                    "prompt": q1_prompt,
                    "hint": "Derived from secure custodian inspection notes",
                    "expected_tokens": self._extract_expected_keywords(c0),
                    "expected_text": c0,
                }
            )

        # Question 2: Secondary hidden detail or brand/feature check
        if len(clauses) > 1:
            c1 = clauses[1]
            questions.append(
                {
                    "id": "Q2",
                    "prompt": "Provide one additional verifying detail (contents, accessory, case, or unique mark on the item):",
                    "hint": "Cross-checked against confidential found submission",
                    "expected_tokens": self._extract_expected_keywords(c1),
                    "expected_text": c1,
                }
            )
        else:
            attrs = found_item.get("extracted_attrs") or {}
            ref_tokens = (attrs.get("brands") or []) + (attrs.get("colors") or []) + (attrs.get("materials") or [])
            if private_text:
                ref_tokens.extend(self._extract_expected_keywords(private_text))
            questions.append(
                {
                    "id": "Q2",
                    "prompt": f"Confirm the exact brand/model, primary color, or distinctive wear marks on this {category.lower()} item:",
                    "hint": "Verified against visual & intake attributes",
                    "expected_tokens": list(dict.fromkeys([t.lower() for t in ref_tokens]))[:8],
                    "expected_text": f"{found_item.get('title', '')} {private_text}",
                }
            )

        # Question 3: Spatial/temporal context corroboration
        detail = found_item.get("location_detail") or ""
        context_tokens = tokenize(f"{loc_name} {detail}")
        questions.append(
            {
                "id": "Q3",
                "prompt": "Where specifically on campus (building, floor, or room/table) do you believe you left it, and roughly when?",
                "hint": "Corroborates spatial-temporal recovery trail",
                "expected_tokens": list(dict.fromkeys(context_tokens))[:8],
                "expected_text": f"{loc_name} {detail}",
            }
        )
        return questions

    def _generate_with_gemini(
        self, found_item: dict[str, Any], lost_item: dict[str, Any], api_key: str
    ) -> list[dict[str, Any]]:
        prompt = (
            "You are the Ownership Verifier Agent in a campus Lost & Found system. "
            "Create 3 concise verification questions to confirm the claimant owns the found item WITHOUT revealing the answers. "
            f"Found item title: {found_item['title']}. Category: {found_item['category']}. "
            f"Confidential custodian notes: {found_item.get('private_details', '')}. "
            f"Found at: {found_item['location_id']} ({found_item.get('location_detail', '')}). "
            "Return STRICT JSON array of 3 objects with keys: id ('Q1','Q2','Q3'), prompt, hint, expected_tokens (array of lowercase keywords/numbers), expected_text."
        )
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
        }
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{DEFAULT_GEMINI_MODEL}:generateContent?key={api_key}"
        )
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            parsed = json.loads(body["candidates"][0]["content"]["parts"][0]["text"])
            if isinstance(parsed, list) and len(parsed) >= 2:
                return parsed[:3]
        except (urllib.error.URLError, KeyError, IndexError, json.JSONDecodeError, TimeoutError):
            pass
        return []

    def evaluate_answers(
        self,
        workflow_id: str,
        match_id: str,
        answers: list[str],
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        match = self.db.get_match(match_id)
        if not match:
            raise ValueError(f"Match {match_id} not found")

        if match["verification_attempts"] >= 3 and match["status"] == "REJECTED":
            raise ValueError("Maximum verification attempts (3) reached for this match. Contact Campus Security.")

        questions = match.get("verification_questions") or []
        if not questions:
            questions = self.generate_questions(workflow_id, match)

        found_item = self.db.get_item(match["found_item_id"], include_private=True) or {}
        private_pool = set(canonical_tokens(tokenize(found_item.get("private_details", ""))))
        private_nums = set(re.findall(r"\b\d{2,6}\b", found_item.get("private_details", "")))

        q_scores: list[float] = []
        feedback_parts: list[str] = []
        for idx, q in enumerate(questions):
            ans = (answers[idx] if idx < len(answers) else "").strip()
            if not ans:
                q_scores.append(0.0)
                feedback_parts.append(f"{q['id']}: No answer provided")
                continue

            ans_tokens = set(canonical_tokens(tokenize(ans)))
            ans_nums = set(re.findall(r"\b\d{2,6}\b", ans))
            exp_tokens = set(canonical_tokens([str(t).lower() for t in q.get("expected_tokens", [])]))
            exp_nums = set(re.findall(r"\b\d{2,6}\b", q.get("expected_text", "")))

            # Check numeric identifiers (high precision signal)
            num_score = 0.0
            if exp_nums:
                num_hits = len(ans_nums & exp_nums)
                num_score = num_hits / len(exp_nums)

            # Check canonical keyword alignment against expected tokens and full private pool
            pool = exp_tokens | (private_pool if idx < 2 else set())
            if pool:
                hits = len(ans_tokens & pool)
                kw_score = min(1.0, hits / max(1, min(3, len(exp_tokens) or 2)))
            else:
                kw_score = 0.5 if len(ans_tokens) >= 2 else 0.2

            # Substring boost for exact phrase matches
            phrase_boost = 0.0
            for tok in ans_tokens:
                if len(tok) >= 4 and tok in (q.get("expected_text", "").lower()):
                    phrase_boost = 0.15
                    break

            if exp_nums and (ans_nums & exp_nums):
                q_score = min(1.0, 0.55 * num_score + 0.45 * max(kw_score, 0.5) + phrase_boost)
            elif exp_nums and not (ans_nums & exp_nums) and idx == 0:
                q_score = min(0.45, kw_score * 0.6)
            else:
                q_score = min(1.0, kw_score + phrase_boost)

            # Bonus if claimant hit hidden digits from private_details anywhere
            if idx < 2 and private_nums and (ans_nums & private_nums):
                q_score = max(q_score, 0.90)

            q_scores.append(round(q_score, 3))
            label = "Strong match" if q_score >= 0.65 else ("Partial match" if q_score >= 0.35 else "Mismatch")
            feedback_parts.append(f"{q['id']}: {label} ({int(q_score * 100)}%)")

        # Weight Q1 & Q2 (secret details) higher than Q3 (location)
        weights = [0.45, 0.35, 0.20][: len(q_scores)]
        w_sum = sum(weights) or 1.0
        overall = round(sum(s * w for s, w in zip(q_scores, weights)) / w_sum, 4)

        if overall >= VERIFICATION_PASS_THRESHOLD:
            new_status = "VERIFIED"
        elif overall >= VERIFICATION_REVIEW_THRESHOLD:
            new_status = "NEEDS_REVIEW"
        else:
            new_status = "REJECTED"

        attempts = int(match.get("verification_attempts", 0)) + 1
        feedback = f"Verification score {int(overall * 100)}%. " + " | ".join(feedback_parts)

        updated = self.db.update_match(
            match_id,
            {
                "claimant_answers": answers,
                "verification_score": overall,
                "verification_feedback": feedback,
                "verification_attempts": attempts,
                "status": new_status,
            },
        )
        assert updated is not None

        if new_status == "VERIFIED":
            self.db.update_item(match["lost_item_id"], {"status": "VERIFIED"})
            self.db.update_item(match["found_item_id"], {"status": "VERIFIED"})

        elapsed = int((time.perf_counter() - t0) * 1000)
        self.db.log_agent_event(
            workflow_id=workflow_id,
            agent_name=self.name,
            action="VERIFY_OWNERSHIP",
            summary=f"Claimant verification for {match_id}: {new_status} ({int(overall * 100)}%).",
            details={
                "match_id": match_id,
                "score": overall,
                "status": new_status,
                "attempt": attempts,
                "per_question": q_scores,
            },
            status="completed" if new_status == "VERIFIED" else "warning",
            duration_ms=elapsed,
        )
        return updated


class NotifierAgent:
    """Agent 4: Sends automated alerts to owners, finders, and campus security."""

    name = "NotifierAgent"

    def __init__(self, db: Database) -> None:
        self.db = db

    def notify_match_detected(self, workflow_id: str, match: dict[str, Any]) -> None:
        lost_item = self.db.get_item(match["lost_item_id"])
        found_item = self.db.get_item(match["found_item_id"])
        if not lost_item or not found_item:
            return
        pct = int(match["overall_score"] * 100)
        self.db.create_notification(
            {
                "recipient_role": "owner",
                "recipient_contact": lost_item["reporter_contact"],
                "match_id": match["id"],
                "item_id": lost_item["id"],
                "title": f"Potential Match Found ({pct}% Confidence)",
                "message": (
                    f"Our Detective Agents found a {match['confidence_tier']} confidence match "
                    f"for your '{lost_item['title']}' at {CAMPUS_LOCATIONS[found_item['location_id']]['name']}. "
                    f"Complete ownership verification to unlock pickup."
                ),
                "channel": "email_sim",
            }
        )
        self.db.create_notification(
            {
                "recipient_role": "finder",
                "recipient_contact": found_item["reporter_contact"],
                "match_id": match["id"],
                "item_id": found_item["id"],
                "title": f"Potential Owner Identified ({pct}%)",
                "message": (
                    f"A lost report ('{lost_item['title']}') matches your found submission '{found_item['title']}'. "
                    f"Ownership verification challenge has been dispatched."
                ),
                "channel": "in_app",
            }
        )
        self.db.log_agent_event(
            workflow_id=workflow_id,
            agent_name=self.name,
            action="DISPATCH_MATCH_ALERTS",
            summary=f"Notified owner ({lost_item['reporter_name']}) and finder ({found_item['reporter_name']}) for {match['id']}.",
            details={"match_id": match["id"], "confidence_pct": pct},
        )

    def notify_verification_result(self, workflow_id: str, match: dict[str, Any]) -> None:
        lost_item = self.db.get_item(match["lost_item_id"])
        found_item = self.db.get_item(match["found_item_id"])
        if not lost_item or not found_item:
            return
        status = match["status"]
        if status == "VERIFIED":
            self.db.create_notification(
                {
                    "recipient_role": "owner",
                    "recipient_contact": lost_item["reporter_contact"],
                    "match_id": match["id"],
                    "item_id": lost_item["id"],
                    "title": f"Ownership Verified! Pickup Code: {match.get('handoff_code', 'PENDING')}",
                    "message": (
                        f"Your ownership of '{found_item['title']}' is confirmed. "
                        f"Collect it at {match.get('handoff_location', 'Campus Security Desk')} "
                        f"({match.get('handoff_slot', 'Today 2:00-5:00 PM')})."
                    ),
                    "channel": "sms_sim",
                }
            )
            self.db.create_notification(
                {
                    "recipient_role": "finder",
                    "recipient_contact": found_item["reporter_contact"],
                    "match_id": match["id"],
                    "item_id": found_item["id"],
                    "title": "Claimant Verified — Handoff Scheduled",
                    "message": (
                        f"The owner of '{found_item['title']}' passed verification. "
                        f"Handoff scheduled at {match.get('handoff_location', 'Campus Security Desk')} "
                        f"(Code: {match.get('handoff_code', '')})."
                    ),
                    "channel": "in_app",
                }
            )
        elif status == "NEEDS_REVIEW":
            self.db.create_notification(
                {
                    "recipient_role": "security",
                    "recipient_contact": "security@campus.edu",
                    "match_id": match["id"],
                    "item_id": found_item["id"],
                    "title": f"Manual Review Needed: {match['id']}",
                    "message": (
                        f"Claimant for '{lost_item['title']}' scored {int(match['verification_score'] * 100)}% "
                        f"on verification. Please review confidential details."
                    ),
                    "channel": "in_app",
                }
            )
        elif status == "REJECTED":
            self.db.create_notification(
                {
                    "recipient_role": "owner",
                    "recipient_contact": lost_item["reporter_contact"],
                    "match_id": match["id"],
                    "item_id": lost_item["id"],
                    "title": "Verification Unsuccessful",
                    "message": (
                        f"Your answers for '{found_item['title']}' did not match confidential custodian notes "
                        f"(Attempt {match['verification_attempts']}/3)."
                    ),
                    "channel": "in_app",
                }
            )

        self.db.log_agent_event(
            workflow_id=workflow_id,
            agent_name=self.name,
            action="NOTIFY_VERIFICATION_OUTCOME",
            summary=f"Sent {status} notifications for {match['id']}.",
            details={"match_id": match["id"], "status": status},
        )

    def notify_recovered(self, workflow_id: str, match: dict[str, Any]) -> None:
        lost_item = self.db.get_item(match["lost_item_id"])
        found_item = self.db.get_item(match["found_item_id"])
        if not lost_item or not found_item:
            return
        for role, contact in [
            ("owner", lost_item["reporter_contact"]),
            ("finder", found_item["reporter_contact"]),
            ("security", "security@campus.edu"),
        ]:
            self.db.create_notification(
                {
                    "recipient_role": role,
                    "recipient_contact": contact,
                    "match_id": match["id"],
                    "item_id": lost_item["id"],
                    "title": f"Case Closed — '{lost_item['title']}' Recovered",
                    "message": f"Pickup code {match['handoff_code']} confirmed at {match['handoff_location']}. Case archived.",
                    "channel": "in_app",
                }
            )
        self.db.log_agent_event(
            workflow_id=workflow_id,
            agent_name=self.name,
            action="DISPATCH_RECOVERY_RECEIPT",
            summary=f"Issued recovery completion receipts for {match['id']}.",
            details={"match_id": match["id"], "handoff_code": match["handoff_code"]},
        )


class RecoveryCoordinatorAgent:
    """Agent 5: Coordinates safe campus handoff location, pickup codes, and case closure."""

    name = "RecoveryCoordinatorAgent"

    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _generate_pickup_code() -> str:
        alphabet = string.ascii_uppercase + string.digits
        code = "".join(secrets.choice(alphabet) for _ in range(6))
        return f"RCV-{code}"

    def schedule_handoff(
        self,
        workflow_id: str,
        match_id: str,
        handoff_slot: str = "Today, 2:00 PM - 5:00 PM",
        custom_location: str = "",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        match = self.db.get_match(match_id)
        if not match:
            raise ValueError(f"Match {match_id} not found")
        found_item = self.db.get_item(match["found_item_id"])
        if not found_item:
            raise ValueError("Found item missing")

        loc_meta = CAMPUS_LOCATIONS.get(found_item["location_id"], CAMPUS_LOCATIONS["central_library"])
        handoff_location = custom_location.strip() or loc_meta["handoff_desk"]
        code = match.get("handoff_code") or self._generate_pickup_code()

        updated = self.db.update_match(
            match_id,
            {
                "status": "HANDOFF_SCHEDULED",
                "handoff_code": code,
                "handoff_location": handoff_location,
                "handoff_slot": handoff_slot,
            },
        )
        self.db.update_item(match["lost_item_id"], {"status": "HANDOFF_SCHEDULED"})
        self.db.update_item(match["found_item_id"], {"status": "HANDOFF_SCHEDULED"})

        elapsed = int((time.perf_counter() - t0) * 1000)
        self.db.log_agent_event(
            workflow_id=workflow_id,
            agent_name=self.name,
            action="SCHEDULE_SAFE_HANDOFF",
            summary=f"Scheduled handoff for {match_id} at {handoff_location} (Code: {code}).",
            details={
                "match_id": match_id,
                "handoff_code": code,
                "handoff_location": handoff_location,
                "handoff_slot": handoff_slot,
            },
            duration_ms=elapsed,
        )
        assert updated is not None
        return updated

    def complete_recovery(self, workflow_id: str, match_id: str, pickup_code: str = "") -> dict[str, Any]:
        t0 = time.perf_counter()
        match = self.db.get_match(match_id)
        if not match:
            raise ValueError(f"Match {match_id} not found")

        expected_code = (match.get("handoff_code") or "").strip().upper()
        provided_code = (pickup_code or "").strip().upper()
        if expected_code and provided_code and provided_code != expected_code:
            raise ValueError(f"Pickup code mismatch. Expected {expected_code}.")

        updated = self.db.update_match(match_id, {"status": "RECOVERED"})
        self.db.update_item(match["lost_item_id"], {"status": "RECOVERED"})
        self.db.update_item(match["found_item_id"], {"status": "RECOVERED"})

        # Close competing candidate matches referencing either recovered item
        for other in self.db.list_matches():
            if other["id"] != match_id and other["status"] not in {"RECOVERED", "REJECTED"}:
                if other["lost_item_id"] == match["lost_item_id"] or other["found_item_id"] == match["found_item_id"]:
                    self.db.update_match(other["id"], {"status": "REJECTED", "verification_feedback": "Superseded by confirmed recovery."})

        elapsed = int((time.perf_counter() - t0) * 1000)
        self.db.log_agent_event(
            workflow_id=workflow_id,
            agent_name=self.name,
            action="COMPLETE_RECOVERY",
            summary=f"Confirmed item handoff and closed case {match_id} as RECOVERED.",
            details={"match_id": match_id, "handoff_code": expected_code},
            duration_ms=elapsed,
        )
        assert updated is not None
        return updated


class AgentOrchestrator:
    """Coordinates the 5 specialized agents across intake, matching, verification, notification, and recovery."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.intake_agent = IntakeVisionAgent(db)
        self.matcher_agent = DetectiveMatcherAgent(db)
        self.verifier_agent = OwnershipVerifierAgent(db)
        self.notifier_agent = NotifierAgent(db)
        self.recovery_agent = RecoveryCoordinatorAgent(db)

    def _gemini_key(self) -> str:
        return self.db.get_setting("gemini_api_key", "") or os.environ.get("GEMINI_API_KEY", "")

    def handle_new_report(
        self,
        payload: dict[str, Any],
        image_path: Path | None = None,
        client_features: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        workflow_id = short_id("WF")
        gemini_key = self._gemini_key()

        item = self.intake_agent.process_submission(
            workflow_id=workflow_id,
            payload=payload,
            image_path=image_path,
            client_features=client_features,
            gemini_api_key=gemini_key,
        )
        discovered = self.matcher_agent.scan_for_item(workflow_id, item)

        matches_out: list[dict[str, Any]] = []
        for match, is_new in discovered:
            if not match.get("verification_questions"):
                self.verifier_agent.generate_questions(workflow_id, match, gemini_api_key=gemini_key)
                match = self.db.get_match(match["id"]) or match
            if is_new:
                self.notifier_agent.notify_match_detected(workflow_id, match)
            matches_out.append(match)

        events = self.db.list_agent_events(limit=25, workflow_id=workflow_id)
        refreshed_item = self.db.get_item(item["id"])
        return {
            "workflow_id": workflow_id,
            "item": refreshed_item,
            "matches_discovered": matches_out,
            "agent_trace": list(reversed(events)),
        }

    def run_autonomous_sweep(self) -> dict[str, Any]:
        workflow_id = short_id("WF")
        gemini_key = self._gemini_key()
        discovered = self.matcher_agent.full_sweep(workflow_id)
        new_count = 0
        for match, is_new in discovered:
            if not match.get("verification_questions"):
                self.verifier_agent.generate_questions(workflow_id, match, gemini_api_key=gemini_key)
                match = self.db.get_match(match["id"]) or match
            if is_new:
                new_count += 1
                self.notifier_agent.notify_match_detected(workflow_id, match)
        events = self.db.list_agent_events(limit=25, workflow_id=workflow_id)
        return {
            "workflow_id": workflow_id,
            "total_active_matches": len(discovered),
            "new_matches": new_count,
            "agent_trace": list(reversed(events)),
        }

    def submit_verification(
        self,
        match_id: str,
        answers: list[str],
        preferred_slot: str = "Today, 2:00 PM - 5:00 PM",
    ) -> dict[str, Any]:
        workflow_id = short_id("WF")
        match = self.verifier_agent.evaluate_answers(workflow_id, match_id, answers)
        if match["status"] == "VERIFIED":
            match = self.recovery_agent.schedule_handoff(workflow_id, match_id, handoff_slot=preferred_slot)
        self.notifier_agent.notify_verification_result(workflow_id, match)
        events = self.db.list_agent_events(limit=20, workflow_id=workflow_id)
        return {"workflow_id": workflow_id, "match": match, "agent_trace": list(reversed(events))}

    def staff_review_decision(
        self,
        match_id: str,
        decision: str,
        staff_note: str = "",
        preferred_slot: str = "Today, 2:00 PM - 5:00 PM",
    ) -> dict[str, Any]:
        workflow_id = short_id("WF")
        match = self.db.get_match(match_id)
        if not match:
            raise ValueError(f"Match {match_id} not found")

        approved = decision.lower() in {"approve", "approved", "verify", "verified"}
        if approved:
            self.db.update_match(
                match_id,
                {
                    "status": "VERIFIED",
                    "verification_feedback": f"Campus Security approved: {staff_note or 'Visual & physical ID verified.'}",
                },
            )
            self.db.update_item(match["lost_item_id"], {"status": "VERIFIED"})
            self.db.update_item(match["found_item_id"], {"status": "VERIFIED"})
            match = self.recovery_agent.schedule_handoff(workflow_id, match_id, handoff_slot=preferred_slot)
        else:
            match = self.db.update_match(
                match_id,
                {
                    "status": "REJECTED",
                    "verification_feedback": f"Campus Security declined: {staff_note or 'Insufficient proof of ownership.'}",
                },
            ) or match

        self.db.log_agent_event(
            workflow_id=workflow_id,
            agent_name="CampusSecurityOfficer",
            action="STAFF_REVIEW_DECISION",
            summary=f"Staff {'APPROVED' if approved else 'DECLINED'} {match_id}.",
            details={"match_id": match_id, "decision": decision, "note": staff_note},
        )
        self.notifier_agent.notify_verification_result(workflow_id, match)
        events = self.db.list_agent_events(limit=20, workflow_id=workflow_id)
        return {"workflow_id": workflow_id, "match": match, "agent_trace": list(reversed(events))}

    def confirm_recovery(self, match_id: str, pickup_code: str = "") -> dict[str, Any]:
        workflow_id = short_id("WF")
        match = self.recovery_agent.complete_recovery(workflow_id, match_id, pickup_code=pickup_code)
        self.notifier_agent.notify_recovered(workflow_id, match)
        events = self.db.list_agent_events(limit=20, workflow_id=workflow_id)
        return {"workflow_id": workflow_id, "match": match, "agent_trace": list(reversed(events))}
