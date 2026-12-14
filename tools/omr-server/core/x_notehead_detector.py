"""Find x-noteheads (spoken rhythm) on a single cropped staff.

Spoken lines are usually written on the middle line, so a staff line runs
through the x. Matched against the raw image those heads scored just under
any usable threshold while clef "8"s and text scored just over it. So:

1. Remove the staff lines, then template-match an x. This finds every x,
   on a line or in a space, plus a few look-alikes.
2. Keep a candidate only if it has the shape of an x: ink along the whole
   length of both diagonals (a hollow head or a rest only touches them in
   places) and almost nothing off them (a filled head or a glyph is solid).
3. Ignore the clef area at the start of the staff, where the 8 of an
   octave clef crosses itself like an x.
"""

from __future__ import annotations

from typing import NamedTuple

import cv2
import numpy as np

from core.staff_geometry import lines_only, staff_extent, staff_line_rows

MIN_TEMPLATE_SCORE = 0.44  # on the line-free image; real heads score 0.5-0.66
# Measured on Hadestown Hades staves (200 + 300 DPI) and the calibration crops:
MIN_DIAGONAL_COVER = 0.80  # real heads 0.83-1.0; rests, hollow heads, a key-signature flat <= 0.75
MAX_OFF_DIAGONAL_INK = 0.15  # real heads <= 0.12; clef glyphs >= 0.17, filled heads ~0.5
CLEF_ZONE_SPACES = 3.0  # the clef starts the staff and is about 3 spaces wide
BAND_MARGIN_SPACES = 0.6  # spoken heads sit on the staff, not on far ledger lines
NMS_RADIUS_SPACES = 1.5  # one head per 1.5 spaces; eighths sit about 3 apart
# Strokes thicken with render DPI: ~2 px at 200 DPI (spacing 12), ~4 px at
# 300 DPI (spacing 17). A diagonal "counts" within spacing/9 px of the line.
STROKE_TOLERANCE_DIVISOR = 9
# A head's strokes stop at its corners; the stem leaves from one side. When two
# or more diagonals run on past the corners, the window sits inside a bigger
# glyph: a 4 of a time signature, a sixteenth's flags (300 DPI, Hadestown).
ARM_SAMPLES = np.linspace(0.65, 1.0, 8)  # points past each corner, as a fraction of size from the centre
MIN_ARM_INK = 0.5
MAX_CONTINUED_ARMS = 1


class XHead(NamedTuple):
    cx: int
    cy: int
    size: int
    score: float


def make_x_template(size: int) -> np.ndarray:
    """A synthetic x of the given size (white strokes on black)."""
    template = np.zeros((size, size), np.uint8)
    thickness = max(1, size // 6)
    cv2.line(template, (0, 0), (size - 1, size - 1), 255, thickness)
    cv2.line(template, (size - 1, 0), (0, size - 1), 255, thickness)
    return template


def _diagonal_cover(ink: np.ndarray, anti: bool, tol: int) -> float:
    size = ink.shape[0]
    hits = 0
    for k in range(size):
        c = size - 1 - k if anti else k
        hits += bool(ink[k, max(0, c - tol):c + tol + 1].any())
    return hits / size


def _off_diagonal_ink(ink: np.ndarray, tol: int) -> float:
    size = ink.shape[0]
    i, j = np.indices(ink.shape)
    near = (np.abs(i - j) <= tol) | (np.abs(i + j - (size - 1)) <= tol)
    return float(ink[~near].mean()) if (~near).any() else 1.0


def _continued_arms(no_lines: np.ndarray, cx: int, cy: int, size: int) -> int:
    """How many of the four diagonals keep going past the head's corners."""
    h, w = no_lines.shape
    count = 0
    for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        hits = total = 0
        for t in ARM_SAMPLES:
            x, y = round(cx + sx * t * size), round(cy + sy * t * size)
            if 0 <= x < w and 0 <= y < h:
                total += 1
                hits += bool(no_lines[max(0, y - 1):y + 2, max(0, x - 1):x + 2].any())
        if total and hits / total >= MIN_ARM_INK:
            count += 1
    return count


def _looks_like_x(binary: np.ndarray, no_lines: np.ndarray, cx: int, cy: int, size: int, spacing: int) -> bool:
    """Both diagonals fully inked (staff line counts), little ink anywhere else (it doesn't)."""
    tol = max(1, round(spacing / STROKE_TOLERANCE_DIVISOR))
    half = size // 2
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            x0, y0 = cx + dx - half, cy + dy - half
            if x0 < 0 or y0 < 0:
                continue
            full = binary[y0:y0 + size, x0:x0 + size] > 0
            bare = no_lines[y0:y0 + size, x0:x0 + size] > 0
            if full.shape != (size, size):
                continue
            cover = min(_diagonal_cover(full, False, tol), _diagonal_cover(full, True, tol))
            if cover >= MIN_DIAGONAL_COVER and _off_diagonal_ink(bare, tol) <= MAX_OFF_DIAGONAL_INK:
                return True
    return False


def find_x_noteheads(binary: np.ndarray, spacing: int) -> list[XHead]:
    """x-heads on one staff crop. `binary` is ink=255; `spacing` is the staff-line gap in px."""
    rows = staff_line_rows(binary)
    if not rows:
        return []
    lines = lines_only(binary, spacing)
    no_lines = cv2.subtract(binary, lines)

    band_top = min(rows) - BAND_MARGIN_SPACES * spacing
    band_bottom = max(rows) + BAND_MARGIN_SPACES * spacing
    first_note_x = staff_extent(lines, min(rows), max(rows))[0] + CLEF_ZONE_SPACES * spacing

    candidates = []
    for size in range(max(6, round(spacing * 0.6)), round(spacing * 1.3) + 1):
        if size > min(no_lines.shape):
            break  # the crop is smaller than the template
        scores = cv2.matchTemplate(no_lines, make_x_template(size), cv2.TM_CCOEFF_NORMED)
        for y, x in zip(*np.where(scores >= MIN_TEMPLATE_SCORE)):
            cx, cy = int(x) + size // 2, int(y) + size // 2
            if band_top <= cy <= band_bottom and cx >= first_note_x:
                candidates.append(XHead(cx, cy, size, float(scores[y, x])))

    # Best score first; a candidate is suppressed only by an accepted head, so a
    # look-alike (or the wrong template size) that fails the shape test can't
    # hide the real head next to it.
    radius = max(12, round(spacing * NMS_RADIUS_SPACES))
    kept: list[XHead] = []
    for head in sorted(candidates, key=lambda h: -h.score):
        if any(abs(head.cx - k.cx) < radius and abs(head.cy - k.cy) < radius for k in kept):
            continue
        if (_looks_like_x(binary, no_lines, head.cx, head.cy, head.size, spacing)
                and _continued_arms(no_lines, head.cx, head.cy, head.size) <= MAX_CONTINUED_ARMS):
            kept.append(head)
    return kept
