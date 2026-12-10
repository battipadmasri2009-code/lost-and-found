"""Pure-Python Image Intelligence engine with optional Gemini Vision REST integration."""

from __future__ import annotations

import base64
import colorsys
import json
import math
import os
import struct
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from typing import Any

from backend.config import DEFAULT_GEMINI_MODEL

# Reference palette for human-readable color naming
NAMED_COLORS: list[tuple[str, tuple[int, int, int]]] = [
    ("Black", (22, 24, 28)),
    ("Charcoal", (58, 62, 70)),
    ("Silver", (188, 194, 202)),
    ("White", (242, 244, 247)),
    ("Navy", (26, 46, 88)),
    ("Blue", (46, 108, 204)),
    ("Sky Blue", (94, 168, 232)),
    ("Teal", (34, 148, 148)),
    ("Green", (46, 138, 76)),
    ("Olive", (102, 114, 54)),
    ("Yellow", (234, 192, 48)),
    ("Orange", (230, 118, 38)),
    ("Red", (202, 46, 54)),
    ("Burgundy", (122, 32, 48)),
    ("Pink", (224, 112, 156)),
    ("Purple", (124, 72, 178)),
    ("Tan", (196, 162, 118)),
    ("Brown", (118, 74, 46)),
]


def nearest_color_name(rgb: tuple[int, int, int]) -> str:
    """Map an RGB tuple to the closest human-readable color name."""
    r, g, b = rgb
    best_name = "Neutral"
    best_dist = float("inf")
    for name, (cr, cg, cb) in NAMED_COLORS:
        dist = (r - cr) ** 2 + (g - cg) ** 2 + (b - cb) ** 2
        if dist < best_dist:
            best_dist = dist
            best_name = name
    return best_name


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png_rgb(
    data: bytes, max_sample_dim: int | None = None
) -> tuple[int, int, list[tuple[int, int, int]]] | None:
    """Decode an 8-bit PNG (RGB, RGBA, Grayscale, or Indexed) into RGB pixels (optionally downsampled on the fly)."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    pos = 8
    width = height = bit_depth = color_type = 0
    palette: list[tuple[int, int, int]] = []
    idat_parts: list[bytes] = []

    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR" and len(chunk) >= 13:
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", chunk[:13])
            if bit_depth != 8 or interlace != 0 or width <= 0 or height <= 0:
                return None
            if width * height > 4_000_000:
                return None
        elif ctype == b"PLTE":
            for i in range(0, len(chunk) - 2, 3):
                palette.append((chunk[i], chunk[i + 1], chunk[i + 2]))
        elif ctype == b"IDAT":
            idat_parts.append(chunk)
        elif ctype == b"IEND":
            break

    if not idat_parts or width == 0 or height == 0:
        return None

    bpp_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    bpp = bpp_map.get(color_type)
    if bpp is None:
        return None

    try:
        raw = zlib.decompress(b"".join(idat_parts))
    except zlib.error:
        return None

    stride = width * bpp
    expected_len = height * (stride + 1)
    if len(raw) < expected_len:
        return None

    prev_row = bytearray(stride)
    pixels: list[tuple[int, int, int]] = []
    idx = 0
    step_y = max(1, (height + max_sample_dim - 1) // max_sample_dim) if max_sample_dim and height > max_sample_dim else 1
    step_x = max(1, (width + max_sample_dim - 1) // max_sample_dim) if max_sample_dim and width > max_sample_dim else 1

    for y in range(height):
        ftype = raw[idx]
        idx += 1
        scan = bytearray(raw[idx : idx + stride])
        idx += stride

        if ftype == 1:
            for i in range(bpp, stride):
                scan[i] = (scan[i] + scan[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                scan[i] = (scan[i] + prev_row[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                a = scan[i - bpp] if i >= bpp else 0
                b = prev_row[i]
                scan[i] = (scan[i] + ((a + b) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = scan[i - bpp] if i >= bpp else 0
                b = prev_row[i]
                c = prev_row[i - bpp] if i >= bpp else 0
                scan[i] = (scan[i] + _paeth_predictor(a, b, c)) & 0xFF

        prev_row = scan
        if y % step_y != 0:
            continue
        if color_type == 2:
            for x in range(0, width, step_x):
                i = x * 3
                pixels.append((scan[i], scan[i + 1], scan[i + 2]))
        elif color_type == 6:
            for x in range(0, width, step_x):
                i = x * 4
                alpha = scan[i + 3] / 255.0
                r = int(scan[i] * alpha + 245 * (1.0 - alpha))
                g = int(scan[i + 1] * alpha + 245 * (1.0 - alpha))
                b = int(scan[i + 2] * alpha + 245 * (1.0 - alpha))
                pixels.append((r, g, b))
        elif color_type == 0:
            for x in range(0, width, step_x):
                v = scan[x]
                pixels.append((v, v, v))
        elif color_type == 4:
            for x in range(0, width, step_x):
                v = scan[x * 2]
                pixels.append((v, v, v))
        elif color_type == 3:
            for x in range(0, width, step_x):
                pidx = scan[x]
                pixels.append(palette[pidx] if pidx < len(palette) else (128, 128, 128))

    out_w = (width + step_x - 1) // step_x
    out_h = (height + step_y - 1) // step_y
    return out_w, out_h, pixels


def encode_png_rgb(width: int, height: int, pixels: list[tuple[int, int, int]]) -> bytes:
    """Encode a flat list of (R, G, B) pixels into a valid PNG byte stream."""
    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)  # Filter type 0 (None)
        row_start = y * width
        for x in range(width):
            r, g, b = pixels[row_start + x]
            raw_rows.extend((r & 0xFF, g & 0xFF, b & 0xFF))

    def make_chunk(chunk_type: bytes, chunk_data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF
        return struct.pack(">I", len(chunk_data)) + chunk_type + chunk_data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    compressed = zlib.compress(bytes(raw_rows), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + make_chunk(b"IHDR", ihdr)
        + make_chunk(b"IDAT", compressed)
        + make_chunk(b"IEND", b"")
    )


def _sample_grid(
    width: int, height: int, pixels: list[tuple[int, int, int]], gw: int, gh: int
) -> list[tuple[int, int, int]]:
    out: list[tuple[int, int, int]] = []
    for gy in range(gh):
        sy = min(height - 1, int((gy + 0.5) * height / gh))
        for gx in range(gw):
            sx = min(width - 1, int((gx + 0.5) * width / gw))
            out.append(pixels[sy * width + sx])
    return out


def compute_features_from_rgb(
    width: int, height: int, pixels: list[tuple[int, int, int]]
) -> dict[str, Any]:
    """Extract HSV histogram, dominant palette, spatial 4x4 grid, dHash, and brightness."""
    sample_32 = _sample_grid(width, height, pixels, 32, 32)
    hue_bins = [0.0] * 12
    neutral_bins = [0.0] * 6  # dark -> light grayscale bins
    color_counts: dict[str, int] = {}
    color_sums: dict[str, list[int]] = {}

    total_lum = 0.0
    foreground_pixels = 0

    for r, g, b in sample_32:
        lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
        total_lum += lum
        h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        # Skip near-white/studio backdrop dominance when naming object colors
        is_backdrop = v > 0.91 and s < 0.10
        if not is_backdrop:
            foreground_pixels += 1
            cname = nearest_color_name((r, g, b))
            color_counts[cname] = color_counts.get(cname, 0) + 1
            acc = color_sums.setdefault(cname, [0, 0, 0])
            acc[0] += r
            acc[1] += g
            acc[2] += b

        if s < 0.16 or v < 0.14:
            n_idx = min(5, int(v * 6))
            weight = 0.15 if (v > 0.85 and s < 0.12) else 1.0
            neutral_bins[n_idx] += weight
        else:
            h_idx = min(11, int(h * 12))
            hue_bins[h_idx] += 1.0

    hist = hue_bins + neutral_bins
    norm = math.sqrt(sum(x * x for x in hist)) or 1.0
    hist = [round(x / norm, 4) for x in hist]

    if not color_counts:
        color_counts["White"] = len(sample_32)
        color_sums["White"] = [240 * len(sample_32), 240 * len(sample_32), 240 * len(sample_32)]

    total_fg = sum(color_counts.values()) or 1
    sorted_colors = sorted(color_counts.items(), key=lambda kv: kv[1], reverse=True)[:3]
    dominant_colors: list[dict[str, Any]] = []
    for cname, cnt in sorted_colors:
        sr, sg, sb = color_sums[cname]
        avg_rgb = (sr // cnt, sg // cnt, sb // cnt)
        dominant_colors.append(
            {
                "name": cname,
                "hex": f"#{avg_rgb[0]:02X}{avg_rgb[1]:02X}{avg_rgb[2]:02X}",
                "ratio": round(cnt / total_fg, 3),
            }
        )

    # 64-bit dHash over 9x8 grayscale grid
    grid_9x8 = _sample_grid(width, height, pixels, 9, 8)
    dhash_bits = 0
    for y in range(8):
        for x in range(8):
            r1, g1, b1 = grid_9x8[y * 9 + x]
            r2, g2, b2 = grid_9x8[y * 9 + x + 1]
            l1 = 0.299 * r1 + 0.587 * g1 + 0.114 * b1
            l2 = 0.299 * r2 + 0.587 * g2 + 0.114 * b2
            if l1 > l2:
                dhash_bits |= 1 << (y * 8 + x)

    # 4x4 normalized RGB spatial signature
    grid_4x4 = _sample_grid(width, height, pixels, 4, 4)
    spatial_grid = [round(c / 255.0, 3) for rgb in grid_4x4 for c in rgb]

    # Simple edge contrast energy
    edges = 0.0
    for y in range(31):
        for x in range(31):
            c = sample_32[y * 32 + x]
            right = sample_32[y * 32 + x + 1]
            down = sample_32[(y + 1) * 32 + x]
            edges += abs(c[0] - right[0]) + abs(c[1] - right[1]) + abs(c[2] - right[2])
            edges += abs(c[0] - down[0]) + abs(c[1] - down[1]) + abs(c[2] - down[2])
    edge_density = round(min(1.0, edges / (31 * 31 * 6 * 65)), 3)

    return {
        "has_image": True,
        "width": width,
        "height": height,
        "aspect_ratio": round(width / max(1, height), 3),
        "brightness": round(total_lum / len(sample_32), 3),
        "edge_density": edge_density,
        "dhash": f"{dhash_bits:016x}",
        "histogram": hist,
        "spatial_grid": spatial_grid,
        "dominant_colors": dominant_colors,
        "primary_color": dominant_colors[0]["name"] if dominant_colors else "Neutral",
    }


def _parse_jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    if not data.startswith(b"\xff\xd8"):
        return None
    pos = 2
    while pos + 9 < len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack(">HH", data[pos + 5 : pos + 9])
            return w, h
        if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
            pos += 2
        else:
            if pos + 4 > len(data):
                break
            seg_len = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
            pos += 2 + seg_len
    return None


def analyze_image_file(
    file_path: Path | str | None,
    client_features: dict[str, Any] | None = None,
    gemini_api_key: str = "",
    description_hint: str = "",
) -> dict[str, Any]:
    """Analyze an image file via native pixel decoding, browser canvas features, and optional Gemini Vision."""
    features: dict[str, Any] = {"has_image": False}

    # Prefer browser-extracted 32x32 pixel buffer if provided (handles JPEG/WebP cleanly)
    if client_features and isinstance(client_features.get("sample_rgb"), list):
        raw_rgb = client_features["sample_rgb"]
        if len(raw_rgb) == 32 * 32 * 3:
            pixels = [
                (int(raw_rgb[i]), int(raw_rgb[i + 1]), int(raw_rgb[i + 2]))
                for i in range(0, len(raw_rgb), 3)
            ]
            w = int(client_features.get("width") or 32)
            h = int(client_features.get("height") or 32)
            features = compute_features_from_rgb(32, 32, pixels)
            features["width"] = w
            features["height"] = h
            features["aspect_ratio"] = round(w / max(1, h), 3)
            features["source"] = "canvas_pixels"

    if not features.get("has_image") and file_path:
        path = Path(file_path)
        if path.exists() and path.is_file():
            raw_bytes = path.read_bytes()
            decoded = decode_png_rgb(raw_bytes, max_sample_dim=64)
            if decoded:
                w, h, pixels = decoded
                features = compute_features_from_rgb(w, h, pixels)
                features["source"] = "native_png_decoder"
            else:
                dims = _parse_jpeg_dimensions(raw_bytes)
                if dims:
                    features = {
                        "has_image": True,
                        "width": dims[0],
                        "height": dims[1],
                        "aspect_ratio": round(dims[0] / max(1, dims[1]), 3),
                        "source": "jpeg_header",
                        "dominant_colors": [],
                    }

    api_key = (gemini_api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
    if api_key and file_path and Path(file_path).exists():
        vision_meta = analyze_image_with_gemini(Path(file_path), api_key, description_hint)
        if vision_meta:
            features["ai_vision"] = vision_meta

    return features


def analyze_image_with_gemini(
    image_path: Path, api_key: str, description_hint: str = ""
) -> dict[str, Any] | None:
    """Optional Gemini Vision REST call (stdlib urllib) for rich semantic & OCR extraction."""
    suffix = image_path.suffix.lower()
    mime_map = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }
    mime_type = mime_map.get(suffix)
    if not mime_type:
        return None

    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    prompt = (
        "You are an Intake Vision Agent for a campus Lost & Found platform. "
        "Analyze this item photo and return STRICT JSON with keys: "
        "item_type (string), brand (string or ''), primary_colors (list of strings), "
        "material (string), distinguishing_marks (list of strings), "
        "ocr_visible_text (list of short strings, mask sensitive digits with *), "
        "summary (one concise sentence). "
        f"Reporter hint: {description_hint or 'none'}."
    )
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": mime_type, "data": b64}},
                ]
            }
        ],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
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
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text = body["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)
    except (urllib.error.URLError, KeyError, IndexError, json.JSONDecodeError, TimeoutError):
        return None


def _cosine_similarity(v1: list[float], v2: list[float]) -> float:
    if not v1 or not v2 or len(v1) != len(v2):
        return 0.0
    dot = sum(a * b for a, b in zip(v1, v2))
    n1 = math.sqrt(sum(a * a for a in v1))
    n2 = math.sqrt(sum(b * b for b in v2))
    if n1 == 0 or n2 == 0:
        return 0.0
    return max(0.0, min(1.0, dot / (n1 * n2)))


def _dhash_similarity(h1: str, h2: str) -> float:
    if not h1 or not h2:
        return 0.0
    try:
        xor = int(h1, 16) ^ int(h2, 16)
        dist = xor.bit_count()
        return max(0.0, 1.0 - dist / 64.0)
    except ValueError:
        return 0.0


def compute_visual_similarity(
    feat_a: dict[str, Any], feat_b: dict[str, Any]
) -> tuple[float, list[str]]:
    """Compute visual similarity [0..1] between two analyzed images."""
    if not feat_a.get("has_image") or not feat_b.get("has_image"):
        return 0.0, []

    reasons: list[str] = []
    hist_a = feat_a.get("histogram") or []
    hist_b = feat_b.get("histogram") or []
    if not hist_a or not hist_b:
        return 0.4, ["Both items include photo evidence"]

    hist_sim = _cosine_similarity(hist_a, hist_b)
    grid_sim = _cosine_similarity(feat_a.get("spatial_grid") or [], feat_b.get("spatial_grid") or [])
    hash_sim = _dhash_similarity(feat_a.get("dhash", ""), feat_b.get("dhash", ""))

    colors_a = {c["name"] for c in feat_a.get("dominant_colors") or []}
    colors_b = {c["name"] for c in feat_b.get("dominant_colors") or []}
    color_overlap = len(colors_a & colors_b) / max(1, len(colors_a | colors_b))

    bright_diff = abs(float(feat_a.get("brightness", 0.5)) - float(feat_b.get("brightness", 0.5)))
    bright_sim = max(0.0, 1.0 - bright_diff * 1.5)

    score = (
        0.36 * hist_sim
        + 0.20 * grid_sim
        + 0.16 * hash_sim
        + 0.22 * color_overlap
        + 0.06 * bright_sim
    )
    score = round(max(0.0, min(1.0, score)), 4)

    if colors_a & colors_b:
        shared = ", ".join(sorted(colors_a & colors_b))
        reasons.append(f"Visual palette overlap ({shared})")
    if hist_sim >= 0.72:
        reasons.append(f"Strong color histogram alignment ({int(hist_sim * 100)}%)")
    if hash_sim >= 0.75:
        reasons.append(f"Perceptual structure similarity ({int(hash_sim * 100)}%)")

    return score, reasons
