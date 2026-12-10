# The Lost & Found Detective

An AI-powered, multi-agent Campus Lost & Found platform that connects lost-item reports with found-item submissions by analyzing **images, descriptions, timestamps, and campus locations** — then autonomously verifies ownership and coordinates safe recovery.

## Coordinated 5-Agent Architecture

1. **`IntakeVisionAgent`** (`backend/agents.py`, `backend/image_intel.py`):
   - Decodes uploaded images (native pure-Python PNG pixel decoder + browser `<canvas>` feature extraction for JPEG/WebP/PNG + optional Gemini Vision REST API).
   - Computes 18-bin HSV color histograms, 4×4 spatial color signatures, 64-bit perceptual `dHash`, dominant named color swatches, and brand/material/cue entities.
   - Automatically masks sensitive digit sequences (IDs, card numbers) from public listings while preserving confidential verification facts.
2. **`DetectiveMatcherAgent`** (`backend/agents.py`, `backend/nlp_matcher.py`):
   - Cross-references Lost and Found reports using a 4-signal weighted model:
     - **Visual Similarity (30%)**: HSV histogram cosine + spatial grid + perceptual `dHash` + dominant palette overlap.
     - **Semantic & Attribute Similarity (35%)**: Category alignment, brand/color/cue overlap, synonym canonicalization, and character trigram Dice similarity.
     - **Spatial Proximity (20%)**: Campus zone coordinate graph distance across 8 campus buildings.
     - **Temporal Plausibility (15%)**: Rewards `found_time >= lost_time` and penalizes impossible timelines.
3. **`OwnershipVerifierAgent`**:
   - Generates 3 non-public challenge questions per match derived from confidential custodian notes (`private_details`) without leaking answers.
   - Scores claimant answers with numeric-identifier precision + canonical token matching, gating transitions into `VERIFIED`, `NEEDS_REVIEW`, or `REJECTED` (with 3-attempt anti-fraud limit and Campus Security manual review escalation).
4. **`NotifierAgent`**:
   - Dispatches role-targeted alerts (`owner`, `finder`, `security`) across in-app, email-sim, and SMS-sim channels on match discovery, verification outcomes, and recovery completion.
5. **`RecoveryCoordinatorAgent`**:
   - Assigns the nearest Safe Campus Handoff Desk, generates unique `RCV-XXXXXX` pickup codes, schedules pickup windows, and closes recovered cases while superseding competing candidate matches.

## Quick Start

```powershell
# Run with Python 3.13 (zero external pip installs required)
py app.py
# Or using explicit Python path:
# C:\Users\batti\AppData\Local\Programs\Python\Python313\python.exe app.py
```

Open `http://127.0.0.1:8080` in your browser.

### Optional Live Gemini Vision Mode
Set `GEMINI_API_KEY` in your environment or enter it via the **⚙ AI Vision Settings** modal in the web UI.

## Running Tests

```powershell
C:\Users\batti\AppData\Local\Programs\Python\Python313\python.exe -m unittest discover -s tests -v
```
