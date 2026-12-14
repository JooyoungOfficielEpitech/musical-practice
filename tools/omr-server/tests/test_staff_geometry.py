"""Measure spans of one cropped staff, read from its barlines."""

import numpy as np

from core.staff_geometry import measure_spans

SPACING = 12
TOP = 50
LEFT = 100
RIGHT = 980
LINE_Y = [TOP + i * SPACING for i in range(5)]
BOTTOM = LINE_Y[-1] + 1


def _staff() -> np.ndarray:
    img = np.full((160, 1000), 255, np.uint8)
    for y in LINE_Y:
        img[y:y + 2, LEFT:RIGHT + 1] = 0
    img[TOP:BOTTOM + 1, LEFT:LEFT + 2] = 0  # system line at the staff start
    return img


def _barline(img, x, width=2):
    img[TOP:BOTTOM + 1, x:x + width] = 0


class TestMeasureSpans:
    def test_spans_run_from_after_the_clef_through_each_barline(self):
        img = _staff()
        for x in (400, 700, RIGHT - 1):
            _barline(img, x)
        spans = measure_spans(img)
        expected = [(LEFT + 3 * SPACING, 401), (401, 701), (701, RIGHT)]
        assert len(spans) == len(expected)
        assert all(abs(a - ea) <= 2 and abs(b - eb) <= 2 for (a, b), (ea, eb) in zip(spans, expected))

    def test_stem_is_not_a_barline(self):
        img = _staff()
        _barline(img, RIGHT - 1)
        img[LINE_Y[1]:LINE_Y[4] + 2, 300:302] = 0  # a stem: 3 spaces, not the whole staff
        assert len(measure_spans(img)) == 1

    def test_double_and_final_barlines_count_once(self):
        img = _staff()
        _barline(img, 500)
        _barline(img, 506)  # double bar
        _barline(img, RIGHT - 8)
        _barline(img, RIGHT - 4, width=5)  # final bar: thin + thick
        assert len(measure_spans(img)) == 2

    def test_first_bar_starts_after_the_key_and_time_signature(self):
        img = _staff()
        img[TOP - 6:BOTTOM + 6, LEFT + 6:LEFT + 32] = 0  # clef
        img[TOP + 2:TOP + 22, LEFT + 40:LEFT + 52] = 0  # time signature, half a space on
        img[TOP + 26:BOTTOM - 1, LEFT + 40:LEFT + 52] = 0
        img[TOP + 20:TOP + 30, LEFT + 100:LEFT + 112] = 0  # first note, four spaces on
        _barline(img, RIGHT - 1)
        (left, _), = measure_spans(img)
        assert LEFT + 52 <= left <= LEFT + 64

    def test_bass_clef_dots_then_time_signature_stay_in_the_prefix(self):
        """Hadestown p211: the bass clef's dots sit 1.1 spaces before the 3/4. A bar
        that starts at the dots holds the time signature and skews every position in it."""
        img = _staff()
        img[TOP - 2:TOP + 30, LEFT + 6:LEFT + 32] = 0  # bass clef body
        img[TOP + 8:TOP + 12, LEFT + 34:LEFT + 38] = 0  # its two dots
        img[TOP + 20:TOP + 24, LEFT + 34:LEFT + 38] = 0
        img[TOP + 2:TOP + 22, LEFT + 51:LEFT + 63] = 0  # 3/4, 13 px (1.1 spaces) after the dots
        img[TOP + 26:BOTTOM - 1, LEFT + 51:LEFT + 63] = 0
        img[TOP + 20:TOP + 30, LEFT + 100:LEFT + 112] = 0  # first note, three spaces on
        _barline(img, RIGHT - 1)
        (left, _), = measure_spans(img)
        assert LEFT + 63 <= left <= LEFT + 75

    def test_notes_close_after_the_clef_do_not_swallow_the_bar(self):
        img = _staff()
        img[TOP - 6:BOTTOM + 6, LEFT + 6:LEFT + 32] = 0  # clef
        for x in list(range(LEFT + 38, LEFT + 95, 12)) + list(range(LEFT + 106, LEFT + 190, 12)):
            img[TOP + 20:TOP + 28, x:x + 8] = 0  # notes packed tighter than a space, up to the bar
        _barline(img, LEFT + 100)
        _barline(img, RIGHT - 1)
        spans = measure_spans(img)
        assert len(spans) == 2 and spans[0][1] <= LEFT + 102

    def test_a_single_line_is_not_a_staff(self):
        img = np.full((60, 300), 255, np.uint8)
        img[30, :] = 0
        assert measure_spans(img) == []

    def test_no_staff_gives_no_spans(self):
        assert measure_spans(np.full((60, 300), 255, np.uint8)) == []
