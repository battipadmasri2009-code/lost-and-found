"""Semantic attribute extraction, privacy redaction, and multi-signal matching."""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any

from backend.config import CAMPUS_LOCATIONS, CATEGORIES, PRIVACY_SENSITIVE_CATEGORIES

STOPWORDS = {
    "a", "an", "the", "in", "on", "at", "near", "by", "with", "and", "or", "of",
    "to", "for", "from", "is", "was", "it", "my", "i", "lost", "found", "left",
    "missing", "dropped", "forgot", "item", "thing", "inside", "outside", "around",
    "maybe", "probably", "looks", "like", "very", "small", "big", "has", "have",
}

SYNONYM_GROUPS = [
    {"backpack", "bag", "rucksack", "knapsack", "daypack", "pack"},
    {"wallet", "billfold", "purse", "cardholder", "pouch"},
    {"laptop", "macbook", "notebook", "ultrabook", "computer", "chromebook"},
    {"headphones", "earphones", "earbuds", "airpods", "headset", "buds"},
    {"phone", "iphone", "smartphone", "mobile", "cellphone", "galaxy", "pixel"},
    {"id", "card", "badge", "studentid", "pass", "keycard", "license"},
    {"keys", "key", "keychain", "fob", "keyfob", "lanyard"},
    {"glasses", "eyeglasses", "spectacles", "sunglasses", "eyewear", "shades"},
    {"bottle", "flask", "hydroflask", "tumbler", "thermos", "waterbottle"},
    {"book", "textbook", "hardcover", "paperback", "manual", "binder", "notebook"},
    {"watch", "smartwatch", "applewatch", "timepiece", "band"},
    {"charger", "adapter", "cable", "powerbank", "usbc"},
]

SYNONYM_MAP: dict[str, str] = {}
for idx, group in enumerate(SYNONYM_GROUPS):
    canonical = sorted(group)[0]
    for word in group:
        SYNONYM_MAP[word] = canonical

KNOWN_BRANDS = {
    "apple", "macbook", "iphone", "ipad", "airpods", "sony", "bose", "samsung",
    "dell", "lenovo", "hp", "asus", "hydro", "hydroflask", "yeti", "stanley",
    "herschel", "jansport", "fjallraven", "nike", "adidas", "rayban", "ray-ban",
    "casio", "seiko", "logitech", "anker", "coach", "fossil", "kindle", "garmin",
    "northface", "patagonia", "sennheiser", "jbl", "pearson", "mcgraw",
}

TEXT_COLORS = {
    "black", "charcoal", "dark", "silver", "gray", "grey", "white", "navy",
    "blue", "sky", "teal", "green", "olive", "yellow", "gold", "orange",
    "red", "crimson", "burgundy", "maroon", "pink", "purple", "violet",
    "tan", "beige", "brown", "leather",
}

MATERIALS = {
    "leather", "canvas", "nylon", "metal", "aluminum", "steel", "plastic",
    "silicone", "glass", "hardcover", "cloth", "denim", "fabric", "titanium",
}

DISTINGUISHING_CUES = {
    "sticker", "stickers", "scratch", "scratches", "scratched", "dent", "dented",
    "crack", "cracked", "engraved", "engraving", "monogram", "initials", "patch",
    "keychain", "lanyard", "zipper", "strap", "sleeve", "case", "tag", "charm",
    "ribbon", "bookmark", "sticky", "label",
}

CATEGORY_KEYWORDS = {
    "ID Card & Documents": {"id", "card", "passport", "license", "badge", "studentid", "permit", "document"},
    "Electronics": {"laptop", "macbook", "phone", "iphone", "ipad", "airpods", "headphones", "earbuds", "charger", "watch", "kindle", "camera", "mouse"},
    "Wallet & Cash": {"wallet", "billfold", "purse", "cardholder", "cash", "pouch"},
    "Books & Notes": {"book", "textbook", "notebook", "binder", "notes", "journal", "calculus", "physics", "novel"},
    "Keys & Access": {"key", "keys", "keychain", "fob", "keyfob", "lanyard", "car"},
    "Personal Accessories": {"glasses", "sunglasses", "rayban", "bottle", "flask", "hydroflask", "umbrella", "jewelry", "ring", "bracelet"},
    "Bags & Apparel": {"backpack", "bag", "jacket", "hoodie", "coat", "hat", "cap", "tote", "duffel", "herschel", "jansport"},
}


def tokenize(text: str) -> list[str]:
    """Normalize text into clean lowercase alphanumeric tokens."""
    cleaned = re.sub(r"[^a-z0-9\s\-]", " ", (text or "").lower())
    raw = [t.strip("-") for t in cleaned.split() if t.strip("-")]
    return [t for t in raw if len(t) > 1 and t not in STOPWORDS]


def canonical_tokens(tokens: list[str]) -> set[str]:
    """Expand tokens using domain synonym canonicalization."""
    out: set[str] = set()
    for t in tokens:
        out.add(SYNONYM_MAP.get(t, t))
    return out


def redact_sensitive_text(text: str) -> tuple[str, bool]:
    """Mask long digit sequences (IDs, card numbers, phones) in public-facing text."""
    redacted = text
    changed = False

    def _mask_digits(m: re.Match[str]) -> str:
        nonlocal changed
        val = m.group(0)
        if len(val) >= 5:
            changed = True
            return "*" * (len(val) - 2) + val[-2:]
        return val

    redacted = re.sub(r"\b\d{5,16}\b", _mask_digits, redacted)
    return redacted, changed


def resolve_location(location_input: str) -> str:
    """Resolve free-text location or ID to a canonical CAMPUS_LOCATIONS key."""
    val = (location_input or "").strip().lower()
    if val in CAMPUS_LOCATIONS:
        return val
    for loc_id, meta in CAMPUS_LOCATIONS.items():
        if val == meta["name"].lower():
            return loc_id
        for alias in meta["aliases"]:
            if alias in val or val in alias:
                return loc_id
    return "central_library"


def infer_category(title: str, description: str, provided_category: str = "") -> str:
    """Infer or validate item category."""
    if provided_category in CATEGORIES and provided_category != "Other":
        return provided_category
    tokens = set(tokenize(f"{title} {description}"))
    best_cat = provided_category if provided_category in CATEGORIES else "Other"
    best_hits = 0
    for cat, kws in CATEGORY_KEYWORDS.items():
        hits = len(tokens & kws)
        if hits > best_hits:
            best_hits = hits
            best_cat = cat
    return best_cat


def extract_attributes(
    title: str,
    description: str,
    category: str = "",
    visual_features: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract structured attributes for matching and privacy protection."""
    combined = f"{title} {description}".strip()
    tokens = tokenize(combined)
    canon = sorted(canonical_tokens(tokens))
    token_set = set(tokens)

    brands = sorted(token_set & KNOWN_BRANDS)
    text_colors = sorted(token_set & TEXT_COLORS)
    visual_colors = [
        c["name"].lower()
        for c in (visual_features or {}).get("dominant_colors", [])
        if isinstance(c, dict) and c.get("name")
    ]
    ai_vision = (visual_features or {}).get("ai_vision") or {}
    if isinstance(ai_vision, dict):
        if ai_vision.get("brand"):
            brands = sorted(set(brands) | {str(ai_vision["brand"]).lower()})
        for vc in ai_vision.get("primary_colors") or []:
            visual_colors.append(str(vc).lower())

    all_colors = sorted(set(text_colors) | set(visual_colors))
    materials = sorted(token_set & MATERIALS)
    cues = sorted(token_set & DISTINGUISHING_CUES)

    resolved_category = infer_category(title, description, category)
    _, has_pii = redact_sensitive_text(description)
    privacy_sensitive = resolved_category in PRIVACY_SENSITIVE_CATEGORIES or has_pii

    return {
        "category": resolved_category,
        "brands": brands,
        "colors": all_colors,
        "materials": materials,
        "distinguishing_cues": cues,
        "tokens": tokens,
        "canonical_tokens": canon,
        "privacy_sensitive": privacy_sensitive,
        "ai_vision_summary": ai_vision.get("summary", "") if isinstance(ai_vision, dict) else "",
    }


def _trigram_dice(a: str, b: str) -> float:
    a = re.sub(r"\s+", " ", a.lower().strip())
    b = re.sub(r"\s+", " ", b.lower().strip())
    if not a or not b:
        return 0.0
    if len(a) < 3 or len(b) < 3:
        return 1.0 if a == b else 0.0
    ta = {a[i : i + 3] for i in range(len(a) - 2)}
    tb = {b[i : i + 3] for i in range(len(b) - 2)}
    return (2.0 * len(ta & tb)) / (len(ta) + len(tb))


def compute_semantic_similarity(item_a: dict[str, Any], item_b: dict[str, Any]) -> tuple[float, list[str]]:
    """Compute semantic & attribute similarity [0..1] between a Lost and Found item."""
    attrs_a = item_a.get("extracted_attrs") or extract_attributes(item_a["title"], item_a["description"], item_a["category"])
    attrs_b = item_b.get("extracted_attrs") or extract_attributes(item_b["title"], item_b["description"], item_b["category"])
    reasons: list[str] = []

    cat_a = item_a.get("category") or attrs_a.get("category", "Other")
    cat_b = item_b.get("category") or attrs_b.get("category", "Other")
    if cat_a == cat_b:
        cat_score = 1.0
        reasons.append(f"Same item category ({cat_a})")
    elif "Other" in (cat_a, cat_b):
        cat_score = 0.45
    else:
        cat_score = 0.08

    canon_a = set(attrs_a.get("canonical_tokens") or [])
    canon_b = set(attrs_b.get("canonical_tokens") or [])
    shared_canon = canon_a & canon_b
    jaccard = len(shared_canon) / max(1, len(canon_a | canon_b))

    # Give higher signal when distinctive nouns overlap vs generic filler
    title_a = set(canonical_tokens(tokenize(item_a.get("title", ""))))
    title_b = set(canonical_tokens(tokenize(item_b.get("title", ""))))
    title_overlap = len(title_a & title_b) / max(1, len(title_a | title_b))

    brands_a = set(attrs_a.get("brands") or [])
    brands_b = set(attrs_b.get("brands") or [])
    if brands_a and brands_b:
        if brands_a & brands_b:
            brand_score = 1.0
            reasons.append(f"Brand/model match ({', '.join(sorted(brands_a & brands_b)).title()})")
        else:
            brand_score = 0.0
    elif brands_a or brands_b:
        brand_score = 0.35
    else:
        brand_score = 0.50

    colors_a = set(attrs_a.get("colors") or [])
    colors_b = set(attrs_b.get("colors") or [])
    if colors_a and colors_b:
        shared_colors = colors_a & colors_b
        color_score = len(shared_colors) / max(1, min(len(colors_a), len(colors_b)))
        if shared_colors:
            reasons.append(f"Color match ({', '.join(sorted(shared_colors)).title()})")
    else:
        color_score = 0.35

    cues_a = set(attrs_a.get("distinguishing_cues") or [])
    cues_b = set(attrs_b.get("distinguishing_cues") or [])
    shared_cues = cues_a & cues_b
    if shared_cues:
        reasons.append(f"Distinguishing detail match ({', '.join(sorted(shared_cues))})")

    text_a = f"{item_a.get('title', '')} {item_a.get('description', '')}"
    text_b = f"{item_b.get('title', '')} {item_b.get('description', '')}"
    trigram = _trigram_dice(text_a, text_b)

    score = (
        0.28 * cat_score
        + 0.24 * min(1.0, jaccard * 1.8)
        + 0.18 * min(1.0, title_overlap * 1.7)
        + 0.14 * brand_score
        + 0.10 * color_score
        + 0.06 * trigram
    )

    if shared_canon and len(shared_canon) >= 2:
        sample = ", ".join(sorted(shared_canon)[:4])
        reasons.append(f"Keyword alignment: {sample}")

    # Hard dampener if categories clearly conflict and token overlap is weak
    if cat_score < 0.2 and jaccard < 0.2:
        score *= 0.45

    return round(max(0.0, min(1.0, score)), 4), reasons


def compute_spatial_similarity(loc_a_id: str, loc_b_id: str, detail_a: str = "", detail_b: str = "") -> tuple[float, str]:
    """Compute campus spatial proximity [0..1] using campus zone coordinates."""
    la = CAMPUS_LOCATIONS.get(loc_a_id)
    lb = CAMPUS_LOCATIONS.get(loc_b_id)
    if not la or not lb:
        return 0.5, "Campus proximity estimated"

    if loc_a_id == loc_b_id:
        detail_bonus = 1.0 if (detail_a and detail_b and _trigram_dice(detail_a, detail_b) > 0.35) else 0.94
        return detail_bonus, f"Same campus building ({la['name']})"

    dist = math.hypot(la["x"] - lb["x"], la["y"] - lb["y"])
    # Campus map spans ~750px diagonally
    score = math.exp(-dist / 360.0)
    score = round(max(0.15, min(0.92, score)), 4)

    if la["zone"] == lb["zone"]:
        score = max(score, 0.72)
        return score, f"Adjacent in {la['zone']} ({la['name']} ↔ {lb['name']})"
    if score >= 0.58:
        return score, f"Nearby campus buildings ({la['name']} ↔ {lb['name']})"
    return score, f"Cross-campus distance ({la['name']} ↔ {lb['name']})"


def _parse_iso(ts: str) -> datetime:
    cleaned = (ts or "").strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return datetime.now(timezone.utc)


def compute_temporal_similarity(lost_time_str: str, found_time_str: str) -> tuple[float, str]:
    """Evaluate timeline plausibility: found should occur at or shortly after lost."""
    t_lost = _parse_iso(lost_time_str)
    t_found = _parse_iso(found_time_str)
    delta_hours = (t_found - t_lost).total_seconds() / 3600.0

    if -2.0 <= delta_hours < 0.0:
        return 0.72, "Reported within ~2h clock variance of loss time"
    if delta_hours < -2.0:
        hours_before = abs(delta_hours)
        penalty = max(0.10, 0.45 * math.exp(-hours_before / 12.0))
        return round(penalty, 4), f"Timeline mismatch: found {hours_before:.1f}h before reported loss"

    if delta_hours <= 3.0:
        return 0.98, f"Found {delta_hours:.1f}h after loss (tight timeline)"
    if delta_hours <= 24.0:
        return 0.88, f"Found {delta_hours:.1f}h after loss (same day)"
    if delta_hours <= 72.0:
        return 0.74, f"Found {delta_hours / 24.0:.1f} days after loss"
    score = max(0.25, 0.70 * math.exp(-(delta_hours - 72.0) / 168.0))
    return round(score, 4), f"Found {delta_hours / 24.0:.1f} days after loss"
