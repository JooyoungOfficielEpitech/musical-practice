"""Geometry of one cropped staff: its lines, where it starts and ends, its bars."""

from __future__ import annotations

from itertools import pairwise

import cv2
import numpy as np

MIN_LINES_PRESENT = 4  # a staff column has at least 4 of its 5 lines drawn
BAR_MERGE_SPACES = 1.0  # double bars and thin+thick final bars are one boundary
FINAL_BAR_SLACK_SPACES = 2.0  # a last bar this close to the staff end closes it
CLEF_SPACES = 3.0  # the clef opens every staff; no note starts inside it
PREFIX_GAP_SPACES = 1.5  # inside clef+key+time: gaps <= 1.1 spaces; before the first note: >= 2.1 (Hadestown)
MAX_PREFIX_SPACES = 12.0  # clef 3 + seven accidentals + a time signature


def binarize(img: np.ndarray) -> np.ndarray:
    """Ink = 255 (Otsu), from a BGR or grayscale crop."""
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    return binary


def staff_line_rows(binary: np.ndarray) -> list[int]:
    """Pixel rows that belong to staff lines (ink across most of the width)."""
    row_ink = np.count_nonzero(binary, axis=1)
    return [i for i, v in enumerate(row_ink) if v > binary.shape[1] * 0.5]


def _line_count(rows: list[int]) -> int:
    return sum(1 for i, r in enumerate(rows) if i == 0 or r - rows[i - 1] > 1)


def staff_spacing(rows: list[int]) -> int:
    """Gap between adjacent staff lines, from the line rows (10 if unknown)."""
    starts = [r for i, r in enumerate(rows) if i == 0 or r - rows[i - 1] > 1]
    gaps = sorted(b - a for a, b in pairwise(starts))
    return gaps[len(gaps) // 2] if gaps else 10


def lines_only(binary: np.ndarray, spacing: int) -> np.ndarray:
    """Just the staff lines: horizontal runs longer than three spaces."""
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, spacing * 3), 1))
    return cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel)


def staff_extent(lines: np.ndarray, top: int, bottom: int) -> tuple[int, int]:
    """First and last column where the staff lines are drawn."""
    present = np.count_nonzero(lines[top:bottom + 1], axis=0) >= MIN_LINES_PRESENT
    columns = np.where(present)[0]
    if not len(columns):
        return 0, lines.shape[1] - 1
    return int(columns[0]), int(columns[-1])


def _barline_columns(binary: np.ndarray, top: int, bottom: int) -> np.ndarray:
    """Columns inked over the whole height of the staff, top line to bottom line."""
    return np.where((binary[top:bottom + 1] > 0).all(axis=0))[0]


def _prefix_end(binary: np.ndarray, no_lines: np.ndarray, top: int, bottom: int, staff_left: int, spacing: int) -> int:
    """Where the clef, key and time signature end: the first empty gap of a
    space or more after the clef. Glyphs inside the prefix sit closer. It
    never runs past the first barline or MAX_PREFIX_SPACES."""
    inked = (no_lines[top:bottom + 1] > 0).any(axis=0)
    full = (binary[top:bottom + 1] > 0).all(axis=0)  # with the lines: barlines cross them
    end = staff_left + round(CLEF_SPACES * spacing)
    limit = min(no_lines.shape[1], staff_left + round(MAX_PREFIX_SPACES * spacing))
    gap = 0
    for x in range(staff_left + spacing, limit):  # past the system line
        if not inked[x]:
            gap += 1
            continue
        if x > end and (full[x] or gap >= PREFIX_GAP_SPACES * spacing):
            return end
        gap = 0
        end = max(end, x + 1)
    return end


def measure_spans(img: np.ndarray) -> list[tuple[float, float]]:
    """(left, right) of each measure on the staff, left to right.

    A barline is a column inked from the top line to the bottom line; stems
    are shorter (3.5 spaces against 4). The first measure starts after the
    clef, key and time signature.
    """
    binary = binarize(img)
    rows = staff_line_rows(binary)
    if _line_count(rows) < 5:
        return []
    top, bottom = min(rows), max(rows)
    spacing = staff_spacing(rows)
    lines = lines_only(binary, spacing)
    left, right = staff_extent(lines, top, bottom)

    first = _prefix_end(binary, cv2.subtract(binary, lines), top, bottom, left, spacing)
    bars: list[list[int]] = []
    for x in _barline_columns(binary, top, bottom):
        if x < first:
            continue  # the system line, and a treble clef's stroke, also span the staff
        if bars and x - bars[-1][-1] <= BAR_MERGE_SPACES * spacing:
            bars[-1].append(int(x))
        else:
            bars.append([int(x)])

    edges = [float(first)] + [(group[0] + group[-1]) / 2 for group in bars]
    if right - edges[-1] > FINAL_BAR_SLACK_SPACES * spacing:
        edges.append(float(right))  # the system ends without a barline
    elif bars:
        edges[-1] = float(right)
    return list(pairwise(edges))
