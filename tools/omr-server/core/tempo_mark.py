#!/usr/bin/env python3
"""Extract and classify printed metronome marks from page images."""

import re
import logging
import numpy as np
import cv2
from typing import Optional

log = logging.getLogger(__name__)


def extract_tempo_mark(img: np.ndarray) -> Optional[dict]:
    """
    Extract tempo mark from page 1 image (top ~30% region).

    Uses RapidOCR to find the tempo number, then classifies the beat unit
    by analyzing the notehead glyph to the left of the '=' symbol.

    Args:
        img: Input image (BGR, full page or cropped top region)

    Returns:
        dict with keys:
            - beat_unit: "quarter", "half", "eighth", "dotted_quarter", "dotted_half"
            - tempo_bpm: BPM of the marked beat unit
            - sound_tempo: Equivalent quarter-note BPM (MusicXML <sound tempo>)
        or None if no valid tempo mark found, low confidence, or result outside [40,200]
    """
    if img is None or img.size == 0:
        log.warning("Empty image passed to extract_tempo_mark")
        return None

    h, w = img.shape[:2]

    # Focus on top 55% of page where tempo mark typically appears
    # (usually near the top, but can extend down to include composer info)
    crop_bottom = int(h * 0.55)
    img_top = img[:crop_bottom, :]

    # Run OCR
    try:
        from rapidocr import RapidOCR
        ocr = RapidOCR()
    except ImportError:
        log.warning("RapidOCR not available for tempo extraction")
        return None

    result = ocr(img_top)
    if not result or not result.txts:
        log.debug("No OCR results found in top region")
        return None

    # Find box matching tempo pattern
    # For metric equivalence (e.g., "♩. = 𝅗𝅥 = 94"), we want the LAST "=" before the number
    # since the number is associated with the nearest (rightmost) glyph
    tempo_match = None
    tempo_box = None
    tempo_conf = 0.0

    for box, txt, conf in zip(result.boxes, result.txts, result.scores):
        # Look for pattern like "= 133" or "(= 133)" or "(♩ = 133)" or "♩.==𝅗𝅥=94"
        # Find ALL occurrences of "=\d{2,3}" and use the LAST one (for metric equivalence)
        matches = list(re.finditer(r'=\s*(\d{2,3})', txt))
        if matches:
            # Use the last match (rightmost), which is associated with the nearest glyph
            match = matches[-1]
            tempo_num = int(match.group(1))
            if 30 <= tempo_num <= 210:  # Reasonable tempo range before filtering
                # Prefer matches with higher confidence
                if conf > 0.60:  # Minimum confidence threshold
                    if conf > tempo_conf:
                        tempo_match = match
                        tempo_box = box
                        tempo_conf = conf

    if not tempo_match:
        log.debug("No tempo mark (=NNN) found in OCR results")
        return None

    if tempo_conf < 0.70:
        log.warning(
            f"Low OCR confidence ({tempo_conf:.2f}) for tempo mark; skipping"
        )
        return None

    tempo_bpm = int(tempo_match.group(1))
    if not (40 <= tempo_bpm <= 200):
        log.warning(f"Tempo {tempo_bpm} outside valid range [40, 200]")
        return None

    # Determine if the glyph associated with this tempo has a dot.
    # In metric equivalence (e.g., "♩. = 𝅗𝅥 = 94"), we look at what's between
    # the previous "=" and this one, not everything before it.
    ocr_text = tempo_match.string
    eq_matches = list(re.finditer(r'=', ocr_text))
    tempo_eq_pos = tempo_match.start()

    # Find the previous "=" if one exists
    prev_eq_pos = -1
    for eq_m in eq_matches:
        if eq_m.start() < tempo_eq_pos:
            prev_eq_pos = eq_m.start()

    # Look for dot between the previous "=" and this one
    if prev_eq_pos >= 0:
        # Metric equivalence: look only between the two "="
        text_between = ocr_text[prev_eq_pos + 1:tempo_eq_pos]
    else:
        # No previous "=": look before this "="
        text_between = ocr_text[:tempo_eq_pos]

    has_dot_in_ocr = '.' in text_between

    # Classify the beat unit from the glyph to the left of '='
    beat_unit = _classify_beat_unit(img_top, tempo_box, tempo_match, has_dot_in_ocr)
    if beat_unit is None:
        # Fallback: use tempo value heuristic
        # Quarter notes are typically fast (120+), half notes are typically slower (60-110)
        if 120 <= tempo_bpm <= 200:
            beat_unit = "quarter"
            log.debug(
                f"Could not classify beat unit from image; using heuristic "
                f"based on tempo {tempo_bpm}: {beat_unit}"
            )
        elif 60 <= tempo_bpm < 120:
            beat_unit = "half"
            log.debug(
                f"Could not classify beat unit from image; using heuristic "
                f"based on tempo {tempo_bpm}: {beat_unit}"
            )
        else:
            log.warning("Could not classify beat unit glyph or use tempo heuristic")
            return None

    # Convert to quarter-note BPM
    sound_tempo = _convert_to_quarter_bpm(tempo_bpm, beat_unit)

    # Validate sound_tempo: must be reasonable for a quarter note
    # Allow wider range for unusual beat units (e.g., dotted notes can produce
    # higher quarter-note tempos)
    if beat_unit in ["dotted_quarter", "dotted_half"]:
        # Dotted notes can legitimately produce faster quarter tempos
        min_tempo, max_tempo = 40, 300
    else:
        min_tempo, max_tempo = 40, 200

    if not (min_tempo <= sound_tempo <= max_tempo):
        log.warning(
            f"Calculated sound_tempo {sound_tempo} outside valid range "
            f"[{min_tempo},{max_tempo}]; skipping"
        )
        return None

    return {
        "beat_unit": beat_unit,
        "tempo_bpm": tempo_bpm,
        "sound_tempo": sound_tempo,
    }


def _classify_beat_unit(
    img: np.ndarray, tempo_box: list, tempo_match: re.Match, has_dot_in_ocr: bool = False
) -> Optional[str]:
    """
    Classify the beat unit glyph to the left of the '=' symbol.

    The note glyph is typically not reliably OCR'd, so we search for
    the dark blob representing the notehead to the left of the tempo box.

    Args:
        img: Image (top region)
        tempo_box: OCR box coordinates [[x1,y1], [x2,y1], [x2,y2], [x1,y2]]
        tempo_match: Regex match object for tempo pattern
        has_dot_in_ocr: True if the OCR text contains a '.' before the '='

    Returns:
        "quarter", "half", "eighth", "dotted_quarter", "dotted_half", or None
    """
    # Extract coordinates from box (typically [[x1,y1], [x2,y1], [x2,y2], [x1,y2]])
    try:
        if tempo_box is None or (hasattr(tempo_box, 'size') and tempo_box.size == 0):
            return None
        if len(tempo_box) < 2:
            return None
        x1, y1 = int(tempo_box[0][0]), int(tempo_box[0][1])
        x2, y2 = int(tempo_box[2][0]), int(tempo_box[2][1])
    except (IndexError, TypeError, ValueError):
        return None

    # Search region: look left of the OCR box for the glyph, but also within
    # the box itself since the OCR text might include the dot (e.g., ".==94")
    search_left = max(0, x1 - 100)
    search_right = min(img.shape[1], x2 + 20)  # Extend slightly right to catch dots
    search_top = max(0, y1 - 20)
    search_bottom = min(img.shape[0], y2 + 20)

    if search_left >= search_right or search_top >= search_bottom:
        return None

    search_crop = img[search_top:search_bottom, search_left:search_right]
    if search_crop.size == 0:
        return None

    # Convert to grayscale
    gray = cv2.cvtColor(search_crop, cv2.COLOR_BGR2GRAY) if len(
        search_crop.shape
    ) == 3 else search_crop

    # Find the rightmost dark blob (the notehead should be closest to the tempo box)
    filled_ratio = _measure_fill_ratio(gray)
    has_dot = _detect_augmentation_dot(gray)

    # Classify based on fill and dot
    # For a quarter note: filled head, solid appearance (high fill ratio)
    # For a half note: hollow head, ring-like appearance (medium fill ratio)
    # For an eighth note: filled head smaller than quarter (medium-high fill ratio)
    # Only classify if we have enough evidence (minimum fill ratio)
    if filled_ratio < 0.08:
        # Not enough dark content to reliably identify a notehead
        # Fall back to OCR text analysis if available
        if has_dot_in_ocr:
            # Dot in OCR text suggests a dotted note
            return "dotted_half"  # Default assumption for dotted notes
        return None

    if has_dot or has_dot_in_ocr:
        if filled_ratio > 0.3:
            return "dotted_quarter"
        elif filled_ratio > 0.15:
            return "dotted_half"
        else:
            return "dotted_half"  # Assume dotted_half if dot detected but fill is low
    else:
        if filled_ratio > 0.35:
            return "quarter"
        elif filled_ratio > 0.15:
            return "eighth"
        elif filled_ratio > 0.08:
            return "half"
        else:
            return None


def _measure_fill_ratio(gray: np.ndarray) -> float:
    """
    Measure the dark-pixel fill ratio of a notehead region.

    Returns ratio between 0 and 1; filled noteheads have higher ratio.
    """
    if gray.size == 0:
        return 0.0

    # Threshold to get dark pixels (music notation is typically dark)
    _, binary = cv2.threshold(gray, 150, 255, cv2.THRESH_BINARY_INV)

    # Count dark pixels
    dark_pixels = cv2.countNonZero(binary)
    total_pixels = binary.size

    return dark_pixels / max(1, total_pixels)


def _detect_augmentation_dot(gray: np.ndarray) -> bool:
    """
    Detect if there's an augmentation dot to the right of the notehead.

    Returns True if a small dark blob is detected on the right edge.
    """
    if gray.size == 0:
        return False

    h, w = gray.shape
    if w < 20:  # Too small to have a dot
        return False

    # Look at the right 20% of the region
    right_region = gray[:, int(w * 0.8) :]

    _, binary = cv2.threshold(right_region, 150, 255, cv2.THRESH_BINARY_INV)

    # Find contours in right region
    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    # Look for small circular contours (dots)
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if 5 < area < 200:  # Reasonable dot size
            # Check circularity
            perimeter = cv2.arcLength(cnt, True)
            if perimeter > 0:
                circularity = 4 * 3.14159 * area / (perimeter * perimeter)
                if circularity > 0.5:  # Fairly circular
                    return True

    return False


def _convert_to_quarter_bpm(bpm: int, beat_unit: str) -> int:
    """
    Convert BPM of a given beat unit to quarter-note BPM.

    Args:
        bpm: Tempo in beats per minute for the given unit
        beat_unit: "quarter", "half", "eighth", "dotted_quarter", "dotted_half"

    Returns:
        Equivalent quarter-note BPM
    """
    conversions = {
        "quarter": 1.0,
        "half": 2.0,
        "eighth": 0.5,
        "dotted_quarter": 1.5,
        "dotted_half": 3.0,
    }

    factor = conversions.get(beat_unit, 1.0)
    quarter_bpm = int(round(bpm * factor))

    return quarter_bpm
