"""Read the printed metronome mark (e.g. "♩ = 133", "𝅗𝅥 = 94") from page 1.

OCR reliably reads the "= NNN" part but drops the note glyph, and the glyph
decides the beat unit: "𝅗𝅥 = 94" means 188 quarter notes per minute, which is
what MusicXML <sound tempo> counts. So OCR finds the number, and the glyph
left of the nearest "=" is classified from the image (hollow vs filled
notehead, augmentation dot).

Anything uncertain returns None, including flagged notes and glyphs with
something attached above the stem. A missing tempo lets the app fall back to
its default and the user's saved multiplier; a guessed one silently plays the
whole score at the wrong speed.
"""

import logging
import re
from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np

log = logging.getLogger(__name__)

# The mark sits in the page header; scanning less than the full page keeps OCR fast.
TOP_FRACTION = 0.55
MIN_OCR_CONFIDENCE = 0.70
TEMPO_PATTERN = re.compile(r"=\s*(\d{2,3})")
# Same window the app trusts (client/lib/audio/musicXmlParser.ts MIN/MAX_SANE_TEMPO).
MIN_SANE_TEMPO = 40
MAX_SANE_TEMPO = 200

QUARTERS_PER_UNIT = {
    "quarter": 1.0,
    "dotted_quarter": 1.5,
    "half": 2.0,
    "dotted_half": 3.0,
}
# MusicXML <beat-unit> name plus whether a <beat-unit-dot/> follows it.
MUSICXML_BEAT_UNIT = {
    "quarter": ("quarter", False),
    "dotted_quarter": ("quarter", True),
    "half": ("half", False),
    "dotted_half": ("half", True),
}

# Anything lighter than this is paper. Kept high on purpose: printed stems are
# often a 1-2 px antialiased grey line that an Otsu threshold drops.
INK_THRESHOLD = 200
# "=" bars, relative to the OCR text-box height (only used to find the "=").
EQ_BAR_MAX_HEIGHT = 0.22
EQ_BAR_MIN_WIDTH = 0.15
EQ_BAR_MAX_WIDTH = 1.2
EQ_BAR_MIN_ASPECT = 2.0
# Everything below is relative to the printed digit height right of the "=".
GLYPH_MIN_HEIGHT = 0.8    # stem + head together
HEAD_MIN_WIDTH = 0.3
STEM_MAX_GAP = 0.3        # a broken stem may float this far above its head
DOT_MIN_SIZE = 0.1
DOT_MAX_SIZE = 0.3
HEAD_ZONE = 0.45          # stem-up glyphs: the head lives in the bottom part
HEAD_ROW_SPAN_SHARE = 0.55
# A filled notehead covers most of its bounding box; a hollow one leaves a hole.
FILLED_MIN_RATIO = 0.6
HOLE_MIN_SHARE = 0.15
# Ink above the head wider than this many stem widths is a flag or a stray
# symbol touching the stem: give up rather than guess.
FLAG_MIN_STEM_MULTIPLE = 2.5

_ocr_engine = None


@dataclass(frozen=True)
class _Box:
    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def w(self) -> int:
        return self.x2 - self.x1

    @property
    def h(self) -> int:
        return self.y2 - self.y1

    def union(self, other: "_Box") -> "_Box":
        return _Box(min(self.x1, other.x1), min(self.y1, other.y1),
                    max(self.x2, other.x2), max(self.y2, other.y2))


def _get_ocr():
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr import RapidOCR
        _ocr_engine = RapidOCR()
    return _ocr_engine


def extract_tempo_mark(img: np.ndarray) -> Optional[dict]:
    """Return {"beat_unit", "tempo_bpm", "sound_tempo"} for page 1, or None.

    beat_unit is a key of QUARTERS_PER_UNIT; tempo_bpm is the printed number;
    sound_tempo is quarter notes per minute (MusicXML <sound tempo>).
    """
    if img is None or img.size == 0:
        return None
    top = img[: int(img.shape[0] * TOP_FRACTION)]
    gray = cv2.cvtColor(top, cv2.COLOR_BGR2GRAY) if top.ndim == 3 else top

    try:
        found = _find_tempo_text(top)
    except Exception as exc:  # OCR is optional: a failure must not fail the OMR job
        log.warning("tempo_mark: OCR failed, no tempo: %s", exc)
        return None
    if found is None:
        return None
    box, tempo_bpm = found

    beat_unit = classify_beat_unit(gray, box)
    if beat_unit is None:
        log.warning("tempo_mark: read '= %d' but could not classify the note glyph; no tempo", tempo_bpm)
        return None

    sound_tempo = round(tempo_bpm * QUARTERS_PER_UNIT[beat_unit])
    if not MIN_SANE_TEMPO <= sound_tempo <= MAX_SANE_TEMPO:
        log.warning("tempo_mark: %s = %d gives %d quarter BPM, outside [%d, %d]; no tempo",
                    beat_unit, tempo_bpm, sound_tempo, MIN_SANE_TEMPO, MAX_SANE_TEMPO)
        return None
    return {"beat_unit": beat_unit, "tempo_bpm": tempo_bpm, "sound_tempo": sound_tempo}


def tempo_direction_fields(mark: dict) -> tuple[str, bool]:
    """MusicXML (<beat-unit> text, has <beat-unit-dot/>) for an extracted mark."""
    return MUSICXML_BEAT_UNIT[mark["beat_unit"]]


def _find_tempo_text(img: np.ndarray) -> Optional[tuple[_Box, int]]:
    result = _get_ocr()(img)
    if not result or result.txts is None:
        return None
    best = None
    for raw_box, txt, conf in zip(result.boxes, result.txts, result.scores):
        matches = list(TEMPO_PATTERN.finditer(txt))
        if not matches or conf < MIN_OCR_CONFIDENCE:
            continue
        if best is None or conf > best[2]:
            xs = [int(p[0]) for p in raw_box]
            ys = [int(p[1]) for p in raw_box]
            # The number after the last "=" belongs to the glyph nearest to it.
            best = (_Box(min(xs), min(ys), max(xs), max(ys)), int(matches[-1].group(1)), conf)
    if best is None:
        return None
    return best[0], best[1]


def classify_beat_unit(gray: np.ndarray, text_box: _Box) -> Optional[str]:
    """Classify the note glyph just left of the last "=" in/near text_box."""
    unit = text_box.h
    band = _Box(
        max(0, text_box.x1 - 3 * unit),
        max(0, text_box.y1 - unit),
        min(gray.shape[1], text_box.x2),
        min(gray.shape[0], text_box.y2 + unit // 2),
    )
    crop = gray[band.y1:band.y2, band.x1:band.x2]
    if crop.size == 0:
        return None
    ink = (crop < INK_THRESHOLD).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    comps = {i: _Box(int(s[0]), int(s[1]), int(s[0] + s[2]), int(s[1] + s[3]))
             for i, s in enumerate(stats) if i > 0}

    eq = _rightmost_equals_sign(list(comps.values()), unit)
    if eq is None:
        return None
    scale = _digit_height(comps.values(), eq)
    if scale is None:
        return None
    left = {i: c for i, c in comps.items() if c.x2 <= eq.x1}

    glyph_ids, glyph = _assemble_glyph(left, scale, eq)
    if glyph is None or glyph.h < GLYPH_MIN_HEIGHT * scale:
        return None
    mask = np.isin(labels[glyph.y1:glyph.y2, glyph.x1:glyph.x2], list(glyph_ids))

    rows = _head_rows(mask)
    if rows is None or _has_ink_beside_stem(mask, rows):
        return None
    head = _notehead_kind(mask, rows)
    if head is None:
        return None
    head_top, head_bottom = glyph.y1 + int(rows.min()), glyph.y1 + int(rows.max())
    dotted = any(
        c.x1 >= glyph.x2
        and DOT_MIN_SIZE * scale <= c.w <= DOT_MAX_SIZE * scale
        and DOT_MIN_SIZE * scale <= c.h <= DOT_MAX_SIZE * scale
        and head_top <= (c.y1 + c.y2) / 2 <= head_bottom  # dots sit beside the head
        for i, c in left.items() if i not in glyph_ids
    )
    if head == "hollow":
        return "dotted_half" if dotted else "half"
    return "dotted_quarter" if dotted else "quarter"


def _rightmost_equals_sign(comps: list[_Box], unit: int) -> Optional[_Box]:
    bars = [
        c for c in comps
        if c.h <= EQ_BAR_MAX_HEIGHT * unit
        and EQ_BAR_MIN_WIDTH * unit <= c.w <= EQ_BAR_MAX_WIDTH * unit
        and c.w >= EQ_BAR_MIN_ASPECT * c.h
    ]
    signs = []
    for i, a in enumerate(bars):
        for b in bars[i + 1:]:
            overlap = min(a.x2, b.x2) - max(a.x1, b.x1)
            gap = abs((a.y1 + a.y2) - (b.y1 + b.y2)) / 2
            if overlap >= 0.6 * min(a.w, b.w) and 0.05 * unit <= gap <= 0.6 * unit:
                signs.append(a.union(b))
    return max(signs, key=lambda s: s.x2) if signs else None


def _digit_height(comps, eq: _Box) -> Optional[int]:
    """Height of the printed number right after the "=": the size reference."""
    mid = (eq.y1 + eq.y2) // 2
    right = sorted((c for c in comps if c.x1 >= eq.x2 and c.y1 <= mid <= c.y2), key=lambda c: c.x1)[:3]
    heights = [c.h for c in right if c.h > eq.h]
    return int(np.median(heights)) if heights else None


def _assemble_glyph(left: dict[int, _Box], scale: int, eq: _Box) -> tuple[set[int], Optional[_Box]]:
    """Group the components of the note glyph nearest to the "=".

    A thin stem can come apart from its head, so pieces that share columns
    and sit within STEM_MAX_GAP of each other vertically are merged. A "(" or
    a dot never shares columns with the head, so they stay out.
    """
    gap = STEM_MAX_GAP * scale
    # Only pieces on the same line as the "=" can seed the glyph; text lines
    # above or below the mark would otherwise win on x position.
    parts = {i: c for i, c in left.items()
             if (c.h >= GLYPH_MIN_HEIGHT * scale or c.w >= HEAD_MIN_WIDTH * scale)
             and c.y1 <= eq.y2 + gap and c.y2 >= eq.y1 - gap}
    if not parts:
        return set(), None
    seed = max(parts, key=lambda i: parts[i].x2)
    ids, box = {seed}, parts[seed]
    grew = True
    while grew:
        grew = False
        for i, c in left.items():
            if i in ids:
                continue
            shares_columns = min(box.x2, c.x2) - max(box.x1, c.x1) > 0
            near = c.y1 <= box.y2 + gap and c.y2 >= box.y1 - gap
            if shares_columns and near:
                ids.add(i)
                box = box.union(c)
                grew = True
    return ids, box


def _row_spans(mask: np.ndarray) -> np.ndarray:
    spans = np.zeros(mask.shape[0], dtype=int)
    for r, row in enumerate(mask):
        cols = np.flatnonzero(row)
        if cols.size:
            spans[r] = cols[-1] - cols[0] + 1
    return spans


def _head_rows(mask: np.ndarray) -> Optional[np.ndarray]:
    zone_top = int(mask.shape[0] * (1 - HEAD_ZONE))
    spans = _row_spans(mask[zone_top:])
    if spans.size == 0 or spans.max() == 0:
        return None
    rows = np.flatnonzero(spans >= HEAD_ROW_SPAN_SHARE * spans.max()) + zone_top
    return rows if rows.size else None


def _has_ink_beside_stem(mask: np.ndarray, head_rows: np.ndarray) -> bool:
    """True if anything wider than a stem sits above the head (flag, arrow...)."""
    spans = _row_spans(mask[: head_rows.min()])
    stem_rows = spans[spans > 0]
    if stem_rows.size == 0:
        return True  # no stem at all: not a stem-up note we can read
    stem_width = max(1, int(np.median(stem_rows)))
    return bool((stem_rows >= FLAG_MIN_STEM_MULTIPLE * stem_width).sum() >= 0.2 * stem_rows.size)


def _notehead_kind(mask: np.ndarray, rows: np.ndarray) -> Optional[str]:
    head = mask[rows.min(): rows.max() + 1]
    cols = np.flatnonzero(head.any(axis=0))
    head = head[:, cols.min(): cols.max() + 1].astype(np.uint8)
    # A hollow head's thin ring often breaks by a pixel or two after thresholding;
    # closing reconnects it so the hole shows up as an inner contour.
    closed = cv2.morphologyEx(head * 255, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, hierarchy = cv2.findContours(closed, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    hole_area = 0.0
    if hierarchy is not None:
        hole_area = sum(cv2.contourArea(c) for c, h in zip(contours, hierarchy[0]) if h[3] >= 0)
    if hole_area >= HOLE_MIN_SHARE * head.size:
        return "hollow"
    if hole_area == 0 and head.mean() >= FILLED_MIN_RATIO:
        return "filled"
    return None
