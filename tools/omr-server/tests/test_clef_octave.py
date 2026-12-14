"""Treble staves: the small 8 under the clef decides the octave, not homr's guess.

Hadestown, Orpheus (a tenor; treble clef with an 8 below on every system):
homr read the 8 on some systems and missed it on others, so in Epic III
Orpheus jumped between about E4 and G5 from one system to the next.
"""

import os
import xml.etree.ElementTree as ET

import cv2
import numpy as np
import pytest

from core.clef_eight import octave_eight_below_clef
from pipeline.clef_octave import apply_octave_clef

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "clef_octave")


def _crop(name: str) -> np.ndarray:
    return cv2.imread(os.path.join(FIXTURES, name), cv2.IMREAD_GRAYSCALE)


def _bottom_line(img: np.ndarray) -> int:
    return int(np.where((img < 128).sum(axis=1) > img.shape[1] * 0.5)[0].max())


class TestEightBelowClef:
    @pytest.mark.parametrize("name", [
        "treble8_orpheus_p104_200dpi.png",
        "treble8_orpheus_p268_300dpi.png",
        "treble8_hermes_p125_300dpi.png",
    ])
    def test_treble_with_eight(self, name):
        assert octave_eight_below_clef(_crop(name)) is True

    @pytest.mark.parametrize("name", [
        "treble_persephone_p113_200dpi.png",
        "treble_eurydice_p125_300dpi.png",
    ])
    def test_plain_treble(self, name):
        assert octave_eight_below_clef(_crop(name)) is False

    def test_bass_clef_is_not_judged(self):
        # No treble tail under the staff: nothing to say about a treble 8.
        assert octave_eight_below_clef(_crop("bass8_hades_p104_200dpi.png")) is None

    def test_no_staff(self):
        assert octave_eight_below_clef(np.full((60, 300), 255, np.uint8)) is None

    def test_lyric_with_loops_under_a_plain_clef_is_not_an_eight(self):
        img = _crop("treble_persephone_p113_200dpi.png").copy()
        bottom = _bottom_line(img)
        # "8" in the lyric line, 2.5 spaces under the staff, below the clef
        cv2.putText(img, "8", (20, bottom + 40), cv2.FONT_HERSHEY_SIMPLEX, 0.45, 0, 1)
        assert octave_eight_below_clef(img) is False

    def test_crop_cut_through_the_staff_is_not_judged(self):
        img = _crop("treble8_orpheus_p104_200dpi.png")
        assert octave_eight_below_clef(img[_bottom_line(img) - 1:]) is None

    def test_eight_drawn_apart_from_the_tail_still_counts(self):
        """At another scan the 8 can come loose from the clef's tail."""
        img = _crop("treble8_orpheus_p104_200dpi.png").copy()
        bottom = _bottom_line(img)
        # The 8 hangs about 1.4-2.6 spaces (17-31 px) under the bottom line; cut a 1 px gap above it.
        img[bottom + 16, :] = 255
        assert octave_eight_below_clef(img) is True


def _staff_xml(octave_change, pitches, sign="G", line=2):
    clef = f"<clef><sign>{sign}</sign><line>{line}</line>"
    if octave_change:
        clef += f"<clef-octave-change>{octave_change}</clef-octave-change>"
    clef += "</clef>"
    notes = "".join(
        f"<note><pitch><step>{s}</step><octave>{o}</octave></pitch><duration>1</duration></note>"
        for s, o in pitches
    )
    return ('<?xml version="1.0"?><score-partwise><part id="P1"><measure number="1">'
            f"<attributes><divisions>1</divisions>{clef}</attributes>{notes}</measure>"
            '<measure number="2"><note><rest/><duration>1</duration></note>'
            f"{notes}</measure></part></score-partwise>")


def _read(xml):
    root = ET.fromstring(xml[xml.index("<score-partwise"):])
    clef = root.find(".//clef")
    return clef.findtext("clef-octave-change"), [(p.findtext("step"), p.findtext("octave")) for p in root.iter("pitch")]


class TestApplyOctaveClef:
    def test_missed_eight_moves_the_staff_down_an_octave(self):
        out = apply_octave_clef(_staff_xml(None, [("E", "5"), ("G", "5")]), has_eight=True)
        assert _read(out) == ("-1", [("E", "4"), ("G", "4")] * 2)
        assert out.startswith('<?xml version="1.0"?>')

    def test_invented_eight_moves_the_staff_up_an_octave(self):
        out = apply_octave_clef(_staff_xml("-1", [("A", "3")]), has_eight=False)
        assert _read(out) == (None, [("A", "4")] * 2)

    def test_agreeing_or_unsure_leaves_it(self):
        xml = _staff_xml("-1", [("A", "3")])
        assert apply_octave_clef(xml, has_eight=True) == xml
        assert apply_octave_clef(xml, has_eight=None) == xml
        plain = _staff_xml(None, [("A", "4")])
        assert apply_octave_clef(plain, has_eight=False) == plain

    def test_other_clefs_are_left_alone(self):
        for sign, line in (("F", 4), ("C", 3)):
            xml = _staff_xml(None, [("A", "3")], sign=sign, line=line)
            assert apply_octave_clef(xml, has_eight=True) == xml

    def test_only_notes_under_the_treble_clef_move(self):
        bass = "<attributes><clef><sign>F</sign><line>4</line></clef></attributes>"
        xml = _staff_xml(None, [("E", "5")]).replace('<measure number="2">', f'<measure number="2">{bass}')
        assert _read(apply_octave_clef(xml, has_eight=True))[1] == [("E", "4"), ("E", "5")]

    def test_unparseable_xml_is_returned_as_is(self):
        assert apply_octave_clef("<score-partwise><part>", has_eight=True) == "<score-partwise><part>"


class TestSingleStaffUsesTheClefImage:
    def test_orpheus_staff_read_without_its_eight_comes_down_an_octave(self, tmp_path):
        from unittest.mock import patch

        from pipeline.staff_processor import process_single_staff

        staff = _crop("treble8_orpheus_p104_200dpi.png")
        raw = _staff_xml(None, [("E", "5"), ("G", "5")])  # what homr gives when it misses the 8
        with (
            patch("core.staff_cropper.replace_x_noteheads", return_value=(staff, [], staff.shape[1])),
            patch("pipeline.staff_processor.run_homr", return_value=raw),
            patch("pipeline.staff_processor.postprocess_musicxml", side_effect=lambda xml: xml),
        ):
            measures = process_single_staff("Orph.", staff, 0, str(tmp_path))["Orph."]

        octaves = [p.findtext("octave") for m in measures for p in m.iter("pitch")]
        assert octaves == ["4"] * 4
