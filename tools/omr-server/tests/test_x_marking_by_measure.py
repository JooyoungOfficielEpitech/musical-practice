"""x-heads are matched to notes measure by measure, not by a guess across the system.

Hadestown, Hades, "Are you brave or stupid, son? / Doesn't matter which one":
two spoken bars, a sung bar, a spoken bar. Spreading the x positions evenly over
all 18 notes marked 7 sung notes as spoken and left 7 spoken ones pitched.
"""

import xml.etree.ElementTree as ET

from pipeline.postprocessor import mark_x_noteheads_in_xml


def _xml(measures):
    """measures: list of lists of ('n'|'r', duration in eighths)."""
    parts = []
    for i, notes in enumerate(measures, 1):
        body = ""
        for kind, dur in notes:
            if kind == "r":
                body += f"<note><rest/><duration>{dur}</duration></note>"
            else:
                body += (f"<note><pitch><step>D</step><octave>3</octave></pitch>"
                         f"<duration>{dur}</duration></note>")
        attrs = "<attributes><divisions>2</divisions></attributes>" if i == 1 else ""
        parts.append(f'<measure number="{i}">{attrs}{body}</measure>')
    return ('<?xml version="1.0"?><score-partwise><part-list><score-part id="P1"/></part-list>'
            f'<part id="P1">{"".join(parts)}</part></score-partwise>')


def _kinds(xml_str):
    root = ET.fromstring(xml_str.split("?>", 1)[-1])
    out = []
    for m in root.iter("measure"):
        s = ""
        for n in m.findall("note"):
            assert len(n.findall("unpitched")) <= 1, "a note was marked twice"
            s += "R" if n.find("rest") is not None else ("X" if n.find("unpitched") is not None else "P")
        out.append(s)
    return out


SPANS = [(100, 400), (400, 700), (700, 1000), (1000, 1300)]
BARS = [
    [("r", 2), ("n", 1), ("n", 1), ("n", 3), ("n", 1)],  # spoken
    [("n", 1), ("n", 2), ("n", 1), ("n", 2), ("r", 2)],  # spoken
    [("n", 1), ("n", 1), ("n", 1), ("n", 1), ("n", 2), ("n", 2)],  # sung
    [("r", 2), ("n", 1), ("n", 1), ("n", 3), ("n", 1)],  # spoken
]
X_AT = [230, 280, 320, 370, 430, 480, 540, 610, 1130, 1180, 1220, 1270]


class TestMarkByMeasure:
    def test_spoken_bars_marked_sung_bar_left_alone(self):
        out = mark_x_noteheads_in_xml(_xml(BARS), X_AT, staff_width=1400, measure_spans=SPANS)
        assert _kinds(out) == ["RXXXX", "XXXXR", "PPPPPP", "RXXXX"]

    def test_mixed_bar_marks_the_note_under_the_x(self):
        # "low ... kkh": a sung half note, a spoken quarter, a rest, a sung eighth
        bars = [[("n", 4), ("n", 2), ("r", 1), ("n", 1)]]
        out = mark_x_noteheads_in_xml(_xml(bars), [260], staff_width=500, measure_spans=[(100, 400)])
        assert _kinds(out) == ["PXRP"]

    def test_more_x_heads_than_notes_marks_the_whole_bar(self):
        # homr merged two spoken eighths into a quarter: 3 x-heads, 2 notes
        bars = [[("n", 2), ("n", 2)], [("n", 2), ("n", 2)]]
        out = mark_x_noteheads_in_xml(_xml(bars), [150, 200, 250], staff_width=800, measure_spans=[(100, 400), (400, 700)])
        assert _kinds(out) == ["XX", "PP"]

    def test_bar_count_mismatch_falls_back_to_whole_system(self):
        out = mark_x_noteheads_in_xml(_xml(BARS), X_AT, staff_width=1400, measure_spans=SPANS[:3])
        assert sum(k.count("X") for k in _kinds(out)) == len(X_AT)


class TestSingleStaffUsesBars:
    def test_x_heads_in_bar_two_mark_bar_two(self, tmp_path):
        """Two bars of two notes; the x-heads open bar 2. A system-wide guess marks notes 2 and 3 of 4."""
        from unittest.mock import patch

        import numpy as np

        from pipeline.staff_processor import process_single_staff

        raw = _xml([[("n", 2), ("n", 2)], [("n", 2), ("n", 2)]])
        staff = np.full((100, 800), 255, np.uint8)
        with (
            patch("core.staff_cropper.replace_x_noteheads", return_value=(staff, [420, 450], 800)),
            patch("pipeline.staff_processor.strip_outside_staff", side_effect=lambda img: img),
            patch("pipeline.staff_processor.measure_spans", return_value=[(100, 400), (400, 700)]),
            patch("pipeline.staff_processor.run_homr", return_value=raw),
            patch("pipeline.staff_processor.postprocess_musicxml", side_effect=lambda xml: xml),
        ):
            measures = process_single_staff("Had.", staff, 0, str(tmp_path))["Had."]

        kinds = ["".join("X" if n.find("unpitched") is not None else "P" for n in m.findall("note")) for m in measures]
        assert kinds == ["PP", "XX"]


class TestMeasureContents:
    def test_decimal_and_blank_durations_do_not_abort_the_staff(self):
        for odd in ("2.0", " ", "?"):
            xml = _xml([[("n", 2), ("n", 2)]]).replace("<duration>2</duration>", f"<duration>{odd}</duration>", 1)
            out = mark_x_noteheads_in_xml(xml, [110], staff_width=500, measure_spans=[(100, 400)])
            assert _kinds(out) == ["XP"], odd

    def test_second_voice_is_placed_by_time_not_document_order(self):
        # voice 1: C (2) D (2); voice 2 after <backup>: E (4). x-heads at the middle and late.
        voice2 = ("<backup><duration>4</duration></backup>"
                  "<note><pitch><step>E</step><octave>3</octave></pitch><duration>4</duration></note>")
        xml = _xml([[("n", 2), ("n", 2)]]).replace("</measure>", voice2 + "</measure>")
        out = mark_x_noteheads_in_xml(xml, [250, 325], staff_width=500, measure_spans=[(100, 400)])
        assert _kinds(out) == ["PXX"]

    def test_grace_note_does_not_take_an_x(self):
        grace = ("<note><grace/><pitch><step>B</step><octave>2</octave></pitch></note>")
        xml = _xml([[("n", 2), ("n", 2)]]).replace("<measure number=\"1\"><attributes><divisions>2</divisions></attributes>",
                                                     "<measure number=\"1\"><attributes><divisions>2</divisions></attributes>" + grace)
        out = mark_x_noteheads_in_xml(xml, [110], staff_width=500, measure_spans=[(100, 400)])
        assert _kinds(out) == ["PXP"]
