"""Generates realistic PNG item illustrations and seeds campus Lost & Found cases."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.agents import AgentOrchestrator
from backend.config import UPLOAD_DIR
from backend.db import Database
from backend.image_intel import encode_png_rgb


def _draw_canvas(bg: tuple[int, int, int], w: int = 160, h: int = 120) -> list[tuple[int, int, int]]:
    pixels: list[tuple[int, int, int]] = []
    for y in range(h):
        shade = int((y / h) * 14) - 7
        row_c = (
            max(0, min(255, bg[0] + shade)),
            max(0, min(255, bg[1] + shade)),
            max(0, min(255, bg[2] + shade)),
        )
        pixels.extend([row_c] * w)
    return pixels


def _fill_rect(
    pixels: list[tuple[int, int, int]],
    w: int,
    h: int,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    color: tuple[int, int, int],
    radius: int = 0,
) -> None:
    for y in range(max(0, y0), min(h, y1)):
        for x in range(max(0, x0), min(w, x1)):
            if radius > 0:
                dx = max(x0 + radius - x, 0, x - (x1 - 1 - radius))
                dy = max(y0 + radius - y, 0, y - (y1 - 1 - radius))
                if dx * dx + dy * dy > radius * radius:
                    continue
            pixels[y * w + x] = color


def _fill_circle(
    pixels: list[tuple[int, int, int]],
    w: int,
    h: int,
    cx: int,
    cy: int,
    r: int,
    color: tuple[int, int, int],
) -> None:
    r2 = r * r
    for y in range(max(0, cy - r), min(h, cy + r + 1)):
        for x in range(max(0, cx - r), min(w, cx + r + 1)):
            if (x - cx) ** 2 + (y - cy) ** 2 <= r2:
                pixels[y * w + x] = color


def _render_backpack(primary: tuple[int, int, int], accent: tuple[int, int, int], bg: tuple[int, int, int], shift: int = 0) -> bytes:
    w, h = 160, 120
    px = _draw_canvas(bg, w, h)
    _fill_rect(px, w, h, 48 + shift, 18, 112 + shift, 102, primary, radius=14)
    _fill_rect(px, w, h, 68 + shift, 10, 92 + shift, 22, accent, radius=4)
    _fill_rect(px, w, h, 56 + shift, 58, 104 + shift, 92, accent, radius=8)
    _fill_rect(px, w, h, 60 + shift, 64, 100 + shift, 67, (225, 225, 230))
    _fill_rect(px, w, h, 72 + shift, 34, 88 + shift, 44, (228, 198, 140), radius=2)
    return encode_png_rgb(w, h, px)


def _render_earbuds(case_color: tuple[int, int, int], accent: tuple[int, int, int], bg: tuple[int, int, int], shift: int = 0) -> bytes:
    w, h = 160, 120
    px = _draw_canvas(bg, w, h)
    _fill_rect(px, w, h, 46 + shift, 26, 114 + shift, 94, case_color, radius=18)
    _fill_rect(px, w, h, 46 + shift, 48, 114 + shift, 51, accent)
    _fill_circle(px, w, h, 80 + shift, 64, 3, (90, 230, 140))
    _fill_circle(px, w, h, 117 + shift, 56, 6, (175, 182, 192))
    _fill_circle(px, w, h, 117 + shift, 56, 3, bg)
    return encode_png_rgb(w, h, px)


def _render_id_card(card_bg: tuple[int, int, int], stripe: tuple[int, int, int], bg: tuple[int, int, int], shift: int = 0) -> bytes:
    w, h = 160, 120
    px = _draw_canvas(bg, w, h)
    _fill_rect(px, w, h, 26 + shift, 24, 134 + shift, 94, card_bg, radius=8)
    _fill_rect(px, w, h, 26 + shift, 24, 134 + shift, 40, stripe, radius=4)
    _fill_rect(px, w, h, 36 + shift, 48, 62 + shift, 82, (200, 212, 226), radius=4)
    _fill_circle(px, w, h, 49 + shift, 60, 7, (76, 92, 122))
    _fill_rect(px, w, h, 70 + shift, 52, 122 + shift, 58, (76, 92, 122))
    _fill_rect(px, w, h, 70 + shift, 64, 114 + shift, 69, (130, 144, 164))
    _fill_rect(px, w, h, 70 + shift, 75, 104 + shift, 80, (130, 144, 164))
    return encode_png_rgb(w, h, px)


def _render_wallet(leather: tuple[int, int, int], stitch: tuple[int, int, int], bg: tuple[int, int, int], shift: int = 0) -> bytes:
    w, h = 160, 120
    px = _draw_canvas(bg, w, h)
    _fill_rect(px, w, h, 30 + shift, 30, 130 + shift, 92, leather, radius=8)
    _fill_rect(px, w, h, 34 + shift, 34, 126 + shift, 36, stitch)
    _fill_rect(px, w, h, 34 + shift, 86, 126 + shift, 88, stitch)
    _fill_rect(px, w, h, 30 + shift, 56, 130 + shift, 60, (76, 46, 26))
    return encode_png_rgb(w, h, px)


def _render_bottle(bottle: tuple[int, int, int], cap: tuple[int, int, int], bg: tuple[int, int, int], shift: int = 0) -> bytes:
    w, h = 160, 120
    px = _draw_canvas(bg, w, h)
    _fill_rect(px, w, h, 66 + shift, 14, 94 + shift, 28, cap, radius=4)
    _fill_rect(px, w, h, 60 + shift, 28, 100 + shift, 104, bottle, radius=10)
    _fill_rect(px, w, h, 64 + shift, 44, 70 + shift, 92, (120, 212, 206), radius=3)
    _fill_rect(px, w, h, 60 + shift, 94, 100 + shift, 104, (32, 42, 48), radius=4)
    return encode_png_rgb(w, h, px)


def _render_headphones(body: tuple[int, int, int], pad: tuple[int, int, int], bg: tuple[int, int, int]) -> bytes:
    w, h = 160, 120
    px = _draw_canvas(bg, w, h)
    _fill_circle(px, w, h, 80, 56, 36, body)
    _fill_circle(px, w, h, 80, 62, 28, bg)
    _fill_rect(px, w, h, 38, 56, 56, 90, pad, radius=8)
    _fill_rect(px, w, h, 104, 56, 122, 90, pad, radius=8)
    return encode_png_rgb(w, h, px)


def _render_book(cover: tuple[int, int, int], pages: tuple[int, int, int], bg: tuple[int, int, int]) -> bytes:
    w, h = 160, 120
    px = _draw_canvas(bg, w, h)
    _fill_rect(px, w, h, 42, 18, 118, 102, cover, radius=4)
    _fill_rect(px, w, h, 42, 18, 52, 102, (148, 36, 42), radius=2)
    _fill_rect(px, w, h, 58, 32, 108, 48, pages, radius=2)
    _fill_rect(px, w, h, 82, 96, 88, 110, (234, 192, 48))
    return encode_png_rgb(w, h, px)


def _render_keys(fob: tuple[int, int, int], metal: tuple[int, int, int], bg: tuple[int, int, int]) -> bytes:
    w, h = 160, 120
    px = _draw_canvas(bg, w, h)
    _fill_circle(px, w, h, 62, 42, 16, metal)
    _fill_circle(px, w, h, 62, 42, 11, bg)
    _fill_rect(px, w, h, 72, 44, 112, 54, metal, radius=3)
    _fill_rect(px, w, h, 98, 54, 108, 62, metal)
    _fill_rect(px, w, h, 44, 56, 76, 92, fob, radius=8)
    return encode_png_rgb(w, h, px)


def _save_png(filename: str, data: bytes) -> Path:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    out_path = UPLOAD_DIR / filename
    out_path.write_bytes(data)
    return out_path


def seed_initial_cases(db: Database, orchestrator: AgentOrchestrator) -> None:
    """Populate initial realistic campus cases if the database is empty."""
    if db.count_items() > 0:
        return

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

    def ts(hours_ago: float) -> str:
        return (now - timedelta(hours=hours_ago)).isoformat()

    # Generate distinct but visually coherent PNGs for matched & unmatched items
    p_bp_lost = _save_png("seed_backpack_lost.png", _render_backpack((30, 56, 112), (24, 42, 86), (235, 240, 248), shift=-4))
    p_bp_found = _save_png("seed_backpack_found.png", _render_backpack((36, 66, 126), (28, 48, 94), (222, 228, 236), shift=5))

    p_pods_lost = _save_png("seed_airpods_lost.png", _render_earbuds((32, 34, 40), (62, 66, 74), (242, 242, 246), shift=-3))
    p_pods_found = _save_png("seed_airpods_found.png", _render_earbuds((38, 40, 46), (68, 72, 82), (232, 235, 240), shift=4))

    p_id_lost = _save_png("seed_id_lost.png", _render_id_card((244, 247, 252), (34, 86, 178), (228, 234, 242), shift=-2))
    p_id_found = _save_png("seed_id_found.png", _render_id_card((240, 244, 250), (38, 92, 186), (218, 224, 234), shift=4))

    p_wallet_lost = _save_png("seed_wallet_lost.png", _render_wallet((168, 112, 66), (212, 166, 118), (240, 238, 234), shift=-4))
    p_wallet_found = _save_png("seed_wallet_found.png", _render_wallet((156, 102, 58), (206, 158, 110), (228, 224, 218), shift=5))

    p_bottle_lost = _save_png("seed_bottle_lost.png", _render_bottle((32, 146, 144), (30, 34, 40), (238, 244, 246), shift=-3))
    p_bottle_found = _save_png("seed_bottle_found.png", _render_bottle((36, 154, 150), (34, 38, 44), (226, 234, 238), shift=4))

    p_hp_lost = _save_png("seed_headphones_lost.png", _render_headphones((192, 198, 206), (144, 150, 160), (240, 242, 246)))
    p_book_found = _save_png("seed_book_found.png", _render_book((186, 48, 56), (244, 240, 228), (234, 236, 240)))
    p_keys_found = _save_png("seed_keys_found.png", _render_keys((46, 148, 86), (186, 194, 204), (234, 238, 242)))

    seed_items: list[tuple[dict[str, Any], Path]] = [
        # Pair 1: Navy Backpack at Central Library
        (
            {
                "report_type": "lost",
                "title": "Navy Herschel Pop Quiz Backpack",
                "description": "Left my navy blue Herschel canvas backpack with tan leather patch in the Central Library 2nd floor study hall.",
                "private_details": "Front zipper pocket holds a TI-84 Plus calculator, orange highlighter, and maroon gym towel.",
                "category": "Bags & Apparel",
                "location_id": "central_library",
                "location_detail": "2nd Floor Quiet Study Zone, Table 14",
                "event_time": ts(9.0),
                "reporter_name": "Arjun Mehta",
                "reporter_contact": "arjun.mehta@campus.edu",
                "image_path": f"/uploads/{p_bp_lost.name}",
            },
            p_bp_lost,
        ),
        (
            {
                "report_type": "found",
                "title": "Dark Blue Canvas Backpack with Leather Diamond Patch",
                "description": "Found an unattended navy blue canvas daypack near the 2nd floor stairwell at Central Library.",
                "private_details": "Inside front pocket: TI-84 Plus graphing calculator, orange highlighter, and maroon towel.",
                "category": "Bags & Apparel",
                "location_id": "central_library",
                "location_detail": "2nd Floor Stairwell Landing",
                "event_time": ts(7.5),
                "reporter_name": "Library Security Desk",
                "reporter_contact": "libdesk@campus.edu",
                "reporter_role": "staff",
                "image_path": f"/uploads/{p_bp_found.name}",
            },
            p_bp_found,
        ),
        # Pair 2: AirPods Pro at Student Union
        (
            {
                "report_type": "lost",
                "title": "Apple AirPods Pro in Matte Black Case",
                "description": "Dropped my AirPods Pro earbuds in a matte black silicone protective case near the Student Union coffee counter.",
                "private_details": "Initials A.K. engraved inside charging lid; small silver carabiner clip attached.",
                "category": "Electronics",
                "location_id": "student_union",
                "location_detail": "Coffee Counter & Booth Seating",
                "event_time": ts(6.0),
                "reporter_name": "Aanya Kapoor",
                "reporter_contact": "aanya.k@campus.edu",
                "image_path": f"/uploads/{p_pods_lost.name}",
            },
            p_pods_lost,
        ),
        (
            {
                "report_type": "found",
                "title": "Black Silicone Wireless Earbuds Case with Carabiner",
                "description": "Turned in matte black AirPods charging case found on a dining booth seat at Student Union Cafeteria.",
                "private_details": "Lid interior has engraved initials A.K. and a tiny silver carabiner clipped on side.",
                "category": "Electronics",
                "location_id": "student_union",
                "location_detail": "Cafeteria Booth Row B",
                "event_time": ts(4.5),
                "reporter_name": "Daniel Ortiz",
                "reporter_contact": "d.ortiz@campus.edu",
                "image_path": f"/uploads/{p_pods_found.name}",
            },
            p_pods_found,
        ),
        # Pair 3: Student ID Card at Engineering Block
        (
            {
                "report_type": "lost",
                "title": "Campus Student ID Card - CS Department",
                "description": "Lost my blue-stripe campus student ID badge 20264829 around Engineering Block A Robotics Lab.",
                "private_details": "Name Maya Lin, ID ending 4829, Computer Science Dept, attached to blue lanyard.",
                "category": "ID Card & Documents",
                "location_id": "engineering_block",
                "location_detail": "Robotics Lab 204 Corridor",
                "event_time": ts(14.0),
                "reporter_name": "Maya Lin",
                "reporter_contact": "maya.lin@campus.edu",
                "image_path": f"/uploads/{p_id_lost.name}",
            },
            p_id_lost,
        ),
        (
            {
                "report_type": "found",
                "title": "Blue-Stripe Student Smart ID Badge",
                "description": "Found a student identification card on a blue lanyard outside Lab 204 in Engineering Block A.",
                "private_details": "Printed name Maya Lin, student ID ending 4829, Computer Science undergraduate.",
                "category": "ID Card & Documents",
                "location_id": "engineering_block",
                "location_detail": "Outside Lab 204",
                "event_time": ts(12.5),
                "reporter_name": "Prof. K. Verma",
                "reporter_contact": "k.verma@campus.edu",
                "reporter_role": "staff",
                "image_path": f"/uploads/{p_id_found.name}",
            },
            p_id_found,
        ),
        # Pair 4: Tan Leather Wallet across adjacent STEM/LHC buildings
        (
            {
                "report_type": "lost",
                "title": "Tan Leather Bifold Wallet",
                "description": "Misplaced my tan brown leather bifold wallet after my 10 AM lecture in Lecture Hall Complex.",
                "private_details": "Contains metro transit pass, $24 cash, library sticker, and Visa card ending 7714.",
                "category": "Wallet & Cash",
                "location_id": "lecture_complex",
                "location_detail": "Lecture Hall 2 Row G",
                "event_time": ts(22.0),
                "reporter_name": "Liam Carter",
                "reporter_contact": "liam.carter@campus.edu",
                "image_path": f"/uploads/{p_wallet_lost.name}",
            },
            p_wallet_lost,
        ),
        (
            {
                "report_type": "found",
                "title": "Brown Leather Wallet Found on Walkway Bench",
                "description": "Found a stitched tan-brown leather bifold wallet on the walkway bench between LHC and Science Wing.",
                "private_details": "Holds metro transit card, $24 cash, and blue Visa ending 7714.",
                "category": "Wallet & Cash",
                "location_id": "science_wing",
                "location_detail": "West Walkway Bench facing LHC",
                "event_time": ts(20.0),
                "reporter_name": "Campus Patrol",
                "reporter_contact": "patrol@campus.edu",
                "reporter_role": "security",
                "image_path": f"/uploads/{p_wallet_found.name}",
            },
            p_wallet_found,
        ),
        # Pair 5: Hydro Flask (will be auto-verified & scheduled as a live handoff demo!)
        (
            {
                "report_type": "lost",
                "title": "Teal Hydro Flask 32oz Water Bottle",
                "description": "Left my teal insulated Hydro Flask bottle with black boot at the Sports Arena basketball court.",
                "private_details": "Hexagonal mountain peak sticker near base and small dent on bottom rim.",
                "category": "Personal Accessories",
                "location_id": "sports_arena",
                "location_detail": "Court 2 Bleachers",
                "event_time": ts(30.0),
                "reporter_name": "Sofia Reyes",
                "reporter_contact": "sofia.reyes@campus.edu",
                "image_path": f"/uploads/{p_bottle_lost.name}",
            },
            p_bottle_lost,
        ),
        (
            {
                "report_type": "found",
                "title": "Teal Insulated Water Flask with Black Base Boot",
                "description": "Collected a teal 32oz stainless water flask left by Court 2 in Sports & Fitness Arena.",
                "private_details": "Features hexagonal mountain sticker near base and small dent on bottom rim.",
                "category": "Personal Accessories",
                "location_id": "sports_arena",
                "location_detail": "Sports Arena Court 2 Sideline",
                "event_time": ts(28.0),
                "reporter_name": "Coach Evans",
                "reporter_contact": "sportsdesk@campus.edu",
                "reporter_role": "staff",
                "image_path": f"/uploads/{p_bottle_found.name}",
            },
            p_bottle_found,
        ),
        # Unmatched Open Backlog
        (
            {
                "report_type": "lost",
                "title": "Sony WH-1000XM5 Silver Wireless Headphones",
                "description": "Lost silver over-ear Sony noise-cancelling headphones in North Hostel common room.",
                "private_details": "Left earcup has slight scuff; stored with USB-C braided cable.",
                "category": "Electronics",
                "location_id": "hostel_quad",
                "location_detail": "North Hostel 1st Floor Lounge",
                "event_time": ts(16.0),
                "reporter_name": "Noah Kim",
                "reporter_contact": "noah.kim@campus.edu",
                "image_path": f"/uploads/{p_hp_lost.name}",
            },
            p_hp_lost,
        ),
        (
            {
                "report_type": "found",
                "title": "Hardcover Calculus Textbook with Yellow Bookmark",
                "description": "Found a red-spine Calculus Early Transcendentals hardcover textbook in Lecture Hall 1.",
                "private_details": "Name 'E. Vance' written inside cover with yellow sticky notes on chapter 7.",
                "category": "Books & Notes",
                "location_id": "lecture_complex",
                "location_detail": "Lecture Hall 1 Podium",
                "event_time": ts(5.0),
                "reporter_name": "LHC Custodian",
                "reporter_contact": "lhc@campus.edu",
                "reporter_role": "staff",
                "image_path": f"/uploads/{p_book_found.name}",
            },
            p_book_found,
        ),
        (
            {
                "report_type": "found",
                "title": "Silver Key & Green Dorm RFID Fob",
                "description": "Found a silver room key attached to a green rectangular RFID dorm fob near the Shuttle Hub bike racks.",
                "private_details": "Fob serial sticker reads BLDG-N-312.",
                "category": "Keys & Access",
                "location_id": "transit_hub",
                "location_detail": "North Bike Rack Shelter",
                "event_time": ts(3.5),
                "reporter_name": "Gate Security",
                "reporter_contact": "security@campus.edu",
                "reporter_role": "security",
                "image_path": f"/uploads/{p_keys_found.name}",
            },
            p_keys_found,
        ),
    ]

    for payload, img_path in seed_items:
        orchestrator.handle_new_report(payload, image_path=img_path)

    # Pre-verify Pair 5 (Hydro Flask) so users immediately see an active scheduled handoff ready to complete
    for m in db.list_matches():
        lost_it = db.get_item(m["lost_item_id"])
        if lost_it and "Hydro Flask" in lost_it["title"]:
            orchestrator.submit_verification(
                m["id"],
                [
                    "It has a hexagonal mountain sticker near the base and a small dent on the bottom rim.",
                    "Teal Hydro Flask 32oz with black protective boot.",
                    "Left it by Sports Arena Court 2 bleachers.",
                ],
                preferred_slot="Today, 4:00 PM - 6:00 PM",
            )
            break
