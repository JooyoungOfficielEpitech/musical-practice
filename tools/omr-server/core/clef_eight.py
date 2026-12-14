"""Is there a small 8 under the treble clef (tenor clef, sounds an octave lower)?

Read from the image because homr is unreliable here: on Hadestown's Orpheus
staves it read the 8 on some systems and missed it on others.

Measured on 75 Hadestown staves at 200 and 300 DPI, in staff spaces below the
bottom line, inside the clef's columns:
- treble with 8: the tail and the 8 reach 2.5-2.7 spaces down, and the 8's two
  loops show as two holes;
- plain treble: the tail reaches 1.4-1.6 spaces, no holes;
- bass clef: nothing taller than 0.9 spaces (bracket ends, a bass clef's own 8
  sits on the bottom line).
"""

from __future__ import annotations

import cv2
import numpy as np

from core.staff_geometry import (
    binarize,
    line_count,
    lines_only,
    staff_extent,
    staff_line_rows,
    staff_spacing,
)

CLEF_COLUMNS_SPACES = (0.5, 3.5)  # treble tails sit at 1.2-3.1 spaces from the staff's left edge
SEARCH_DEPTH_SPACES = 4.0
TAIL_MIN_SPACES = 1.0  # a treble tail hangs >= 1.4 spaces below the staff
EIGHT_TOP_MAX_SPACES = 1.8  # the 8 starts right under the tail; lyrics start lower
MIN_HOLE_PX = 2


def _holes(component: np.ndarray) -> int:
    """Background regions fully enclosed by the component."""
    background = np.pad(1 - component, 1, constant_values=1)
    n, _, stats, _ = cv2.connectedComponentsWithStats(background, connectivity=4)
    # Label 0 is the component itself, label 1 the outside (it touches the padding).
    return sum(1 for j in range(2, n) if stats[j, cv2.CC_STAT_AREA] >= MIN_HOLE_PX)


def octave_eight_below_clef(img: np.ndarray) -> bool | None:
    """True: treble clef with an 8 below. False: plain treble clef.
    None: no staff, or no treble clef tail to judge (bass clef, clipped crop)."""
    binary = binarize(img)
    rows = staff_line_rows(binary)
    if line_count(rows) < 5:
        return None
    spacing = staff_spacing(rows)
    bottom = max(rows)
    left, _ = staff_extent(lines_only(binary, spacing), min(rows), bottom)

    x0 = left + round(CLEF_COLUMNS_SPACES[0] * spacing)
    x1 = left + round(CLEF_COLUMNS_SPACES[1] * spacing)
    y0, y1 = bottom + 1, min(binary.shape[0], bottom + round(SEARCH_DEPTH_SPACES * spacing))
    if y1 <= y0 or x1 <= x0:
        return None
    region = (binary[y0:y1, x0:x1] > 0).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(region, connectivity=8)

    has_tail = False
    for i in range(1, n):
        x, y, w, h, _area = stats[i]
        if y == 0 and h >= TAIL_MIN_SPACES * spacing:
            has_tail = True
        if y <= EIGHT_TOP_MAX_SPACES * spacing and _holes((labels[y:y + h, x:x + w] == i).astype(np.uint8)) >= 2:
            return True
    return False if has_tail else None
