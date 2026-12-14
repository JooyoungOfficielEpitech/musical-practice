"""x-notehead detection on synthetic staves: what counts as an x and what doesn't.

Spoken lines in vocal scores are usually written on the middle line, so a staff
line runs straight through the x. Those heads used to score just under the
template threshold (Hadestown, Hades' spoken lines: 0.45 against 0.49) and
came through as pitched notes.
"""

import cv2
import numpy as np

from core.staff_cropper import replace_x_noteheads

SPACING = 12
TOP = 50
LEFT = 100
LINE_Y = [TOP + i * SPACING for i in range(5)]
MIDDLE = LINE_Y[2]


# An x-head as engraved at 200 DPI (taken from a scan): 13 px wide, uneven
# strokes, centre rows 5-6 where a staff line runs through it.
X_STAMP = [
    "##.........##",
    "###.......###",
    ".###.....##..",
    "..###...##...",
    "...######....",
    "....####.....",
    "....####.....",
    "...######....",
    "..###...##...",
    ".###.....##..",
    "###.......###",
    "##.........#.",
]


def _staff(width: int = 1000) -> np.ndarray:
    img = np.full((150, width), 255, np.uint8)
    for y in LINE_Y:
        img[y:y + 2, LEFT:width - 20] = 0
    return img


def _x_head(img, cx, cy):
    """Stamp an x-head whose crossing sits on row cy (and cy+1), stem down on the left."""
    top, left = cy - 5, cx - 6
    for r, row in enumerate(X_STAMP):
        for c, ch in enumerate(row):
            if ch == "#":
                img[top + r, left + c] = 0
    img[top + 11:top + 11 + 36, left:left + 2] = 0


def _round_head(img, cx, cy, filled):
    cv2.ellipse(img, (cx, cy), (7, 5), -20, 0, 360, 0, -1 if filled else 2)
    cv2.line(img, (cx + 7, cy), (cx + 7, cy - 40), 0, 2)


def _found(img):
    _, xs, _ = replace_x_noteheads(img)
    return xs


class TestXHeadShapes:
    def test_x_heads_crossed_by_a_staff_line_are_found(self):
        img = _staff()
        centers = [250, 310, 370, 430]
        for cx in centers:
            _x_head(img, cx, MIDDLE)
        xs = _found(img)
        assert len(xs) == len(centers)
        assert all(abs(x - c) <= 3 for x, c in zip(xs, centers))

    def test_x_heads_in_spaces_are_found(self):
        img = _staff()
        for cx in (300, 360, 420):
            _x_head(img, cx, MIDDLE + SPACING // 2)
        assert len(_found(img)) == 3

    def test_round_noteheads_are_not_x_heads(self):
        img = _staff()
        for i, cx in enumerate(range(250, 850, 60)):
            _round_head(img, cx, LINE_Y[i % 5] + (SPACING // 2 if i % 2 else 0), filled=i % 3 != 0)
        assert _found(img) == []

    def test_the_eight_under_an_octave_clef_is_not_an_x_head(self):
        img = _staff()
        cv2.putText(img, "8", (LEFT + 4, LINE_Y[4] + 22), cv2.FONT_HERSHEY_SIMPLEX, 0.5, 0, 2)
        for cx in (300, 360):
            _round_head(img, cx, MIDDLE, filled=True)
        assert _found(img) == []

    def test_nothing_in_the_clef_counts(self):
        """The clef area opens every staff; an x shape there is part of a clef (the 8)."""
        img = _staff()
        _x_head(img, LEFT + 18, MIDDLE)
        assert _found(img) == []
        _x_head(img, LEFT + 6 * SPACING, MIDDLE)
        assert len(_found(img)) == 1

    def test_spoken_and_sung_notes_in_one_system(self):
        img = _staff()
        for cx in (250, 300, 350):
            _x_head(img, cx, MIDDLE)
        for cx in (450, 500, 550):
            _round_head(img, cx, LINE_Y[1], filled=True)
        xs = _found(img)
        assert len(xs) == 3 and max(xs) < 400


class TestDetectorEdgeCases:
    def test_crop_smaller_than_the_template_finds_nothing(self):
        from core.x_notehead_detector import find_x_noteheads

        thin = np.zeros((8, 200), np.uint8)
        thin[3] = 255
        assert find_x_noteheads(thin, 12) == []

    def test_a_rejected_top_candidate_does_not_hide_its_neighbour(self, monkeypatch):
        """Shape check first, then suppression: the best-scoring window for a head can fail
        the shape test (wrong template size) while a neighbouring candidate passes."""
        import core.x_notehead_detector as xd
        from core.staff_geometry import binarize

        img = _staff()
        _x_head(img, 300, MIDDLE)
        real = xd._looks_like_x
        calls = []

        def first_fails(*args):
            calls.append(args)
            return len(calls) > 1 and real(*args)

        monkeypatch.setattr(xd, "_looks_like_x", first_fails)
        heads = xd.find_x_noteheads(binarize(img), SPACING)
        assert len(heads) == 1 and abs(heads[0].cx - 300) <= 3


class TestPartsOfLargerGlyphs:
    """300 DPI, real Hadestown crops. A small x-shaped window inside a bigger glyph
    passed the shape test; its strokes run on past the window's corners."""

    FIXTURES = __import__("os").path.join(__import__("os").path.dirname(__file__), "fixtures", "xhead_fp")

    def _heads(self, name):
        import os

        from core.staff_geometry import binarize, staff_line_rows, staff_spacing
        from core.x_notehead_detector import find_x_noteheads

        img = cv2.imread(os.path.join(self.FIXTURES, name), cv2.IMREAD_GRAYSCALE)
        binary = binarize(img)
        return find_x_noteheads(binary, staff_spacing(staff_line_rows(binary)))

    def test_courtesy_time_signature_is_not_two_x_heads(self):
        # Why We Build The Wall p176: the 4/4 at the end of a system
        assert self._heads("courtesy_time_signature_p176_300dpi.png") == []

    def test_two_flags_on_a_sixteenth_are_not_an_x_head(self):
        # p173: the sung sixteenth in bar 27 came out spoken
        assert self._heads("sixteenth_flags_p173_300dpi.png") == []

    def test_spoken_heads_still_found(self):
        xs = sorted(h.cx for h in self._heads("spoken_p287_300dpi.png"))
        assert len(xs) == 4 and all(abs(a - b) <= 3 for a, b in zip(xs, (462, 584, 806, 928)))

    def test_head_whose_stem_side_runs_on_is_kept(self):
        # Hades p211 "You're not from around here": at 300 DPI two heads have one
        # arm running into the stem or a neighbouring mark; one arm is allowed.
        xs = sorted(h.cx for h in self._heads("spoken_stem_side_p211_300dpi.png"))
        assert len(xs) == 16 and any(abs(x - 658) <= 3 for x in xs) and any(abs(x - 1733) <= 3 for x in xs)
