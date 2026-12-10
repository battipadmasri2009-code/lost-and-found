"""Configuration, campus spatial graph, taxonomy, and scoring thresholds."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

if os.environ.get("VERCEL"):
    UPLOAD_DIR = Path("/tmp/uploads")
    DB_PATH = Path("/tmp/detective.db")
else:
    UPLOAD_DIR = BASE_DIR / "uploads"
    DB_PATH = BASE_DIR / "detective.db"

CATEGORIES = [
    "ID Card & Documents",
    "Electronics",
    "Wallet & Cash",
    "Books & Notes",
    "Keys & Access",
    "Personal Accessories",
    "Bags & Apparel",
    "Other",
]

PRIVACY_SENSITIVE_CATEGORIES = {
    "ID Card & Documents",
    "Wallet & Cash",
    "Electronics",
}

CAMPUS_LOCATIONS = {
    "central_library": {
        "name": "Central Library",
        "x": 480,
        "y": 300,
        "zone": "Academic Core",
        "handoff_desk": "Central Library Front Security Desk",
        "aliases": [
            "library", "central library", "main library", "reading room",
            "study hall", "silent zone", "library 2f", "library cafe", "stacks",
        ],
    },
    "student_union": {
        "name": "Student Union & Cafeteria",
        "x": 320,
        "y": 470,
        "zone": "Campus Commons",
        "handoff_desk": "Student Union Info Hub (Ground Floor)",
        "aliases": [
            "student union", "union", "cafeteria", "canteen", "food court",
            "dining hall", "coffee shop", "student center", "commons",
        ],
    },
    "engineering_block": {
        "name": "Engineering Block A",
        "x": 700,
        "y": 240,
        "zone": "STEM Quadrant",
        "handoff_desk": "Engineering Block A Reception Desk",
        "aliases": [
            "engineering", "eng block", "block a", "cs lab", "computer lab",
            "robotics lab", "ece", "makerspace", "maker lab",
        ],
    },
    "lecture_complex": {
        "name": "Lecture Hall Complex",
        "x": 580,
        "y": 460,
        "zone": "Academic Core",
        "handoff_desk": "LHC Custodian & Lost Property Counter",
        "aliases": [
            "lecture hall", "lecture complex", "lhc", "auditorium",
            "seminar room", "hall 1", "hall 2", "hall 3", "classroom",
        ],
    },
    "science_wing": {
        "name": "Science Lab Wing",
        "x": 770,
        "y": 420,
        "zone": "STEM Quadrant",
        "handoff_desk": "Science Wing Security Post",
        "aliases": [
            "science", "science wing", "chemistry lab", "physics lab",
            "bio lab", "research wing", "microscopy",
        ],
    },
    "sports_arena": {
        "name": "Sports & Fitness Arena",
        "x": 180,
        "y": 270,
        "zone": "West Athletics",
        "handoff_desk": "Sports Arena Front Desk",
        "aliases": [
            "sports", "arena", "gym", "fitness", "basketball court",
            "stadium", "track", "locker room", "swimming pool", "tennis",
        ],
    },
    "hostel_quad": {
        "name": "North Hostel Courtyard",
        "x": 220,
        "y": 620,
        "zone": "Residential",
        "handoff_desk": "Hostel Warden & Night Desk",
        "aliases": [
            "hostel", "dorm", "residence hall", "quad", "courtyard",
            "common room", "laundry room", "north hostel",
        ],
    },
    "transit_hub": {
        "name": "Main Gate & Shuttle Hub",
        "x": 500,
        "y": 720,
        "zone": "Perimeter Access",
        "handoff_desk": "Main Gate Campus Security HQ",
        "aliases": [
            "main gate", "gate", "shuttle", "bus stop", "parking",
            "bike rack", "transit", "entrance", "plaza",
        ],
    },
}

# Base weights when both items have visual data
MATCH_WEIGHTS = {
    "visual": 0.30,
    "semantic": 0.35,
    "spatial": 0.20,
    "temporal": 0.15,
}

# Fallback weights when at least one item lacks visual features
TEXT_ONLY_WEIGHTS = {
    "visual": 0.0,
    "semantic": 0.52,
    "spatial": 0.28,
    "temporal": 0.20,
}

MATCH_THRESHOLD = 0.50
HIGH_CONFIDENCE_THRESHOLD = 0.74
MEDIUM_CONFIDENCE_THRESHOLD = 0.60
VERIFICATION_PASS_THRESHOLD = 0.68
VERIFICATION_REVIEW_THRESHOLD = 0.45

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
