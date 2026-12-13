"""Tests for pipeline.clef_repair — a C clef in a vocal part is a misread clef."""

import copy
import xml.etree.ElementTree as ET

from pipeline.clef_repair import repair_misread_clefs

BASS_8VB = ("F", "4", "-1")
TREBLE = ("G", "2", None)
ALTO = ("C", "3", None)


def _note(step: str, octave: int, alter: int = 0, chord: bool = False) -> ET.Element:
    note = ET.Element("note")
    if chord:
        ET.SubElement(note, "chord")
    p = ET.SubElement(note, "pitch")
    ET.SubElement(p, "step").text = step
    if alter:
        ET.SubElement(p, "alter").text = str(alter)
    ET.SubElement(p, "octave").text = str(octave)
    ET.SubElement(note, "duration").text = "1"
    ET.SubElement(note, "type").text = "quarter"
    return note


def _measure(notes, clef=None, fifths=None) -> ET.Element:
    m = ET.Element("measure")
    if clef or fifths is not None:
        attrs = ET.SubElement(m, "attributes")
        if fifths is not None:
            ET.SubElement(ET.SubElement(attrs, "key"), "fifths").text = str(fifths)
        if clef:
            c = ET.SubElement(attrs, "clef")
            ET.SubElement(c, "sign").text = clef[0]
            ET.SubElement(c, "line").text = clef[1]
            if clef[2]:
                ET.SubElement(c, "clef-octave-change").text = clef[2]
    m.extend(notes)
    return m


def _pitches(measure):
    return [
        (n.findtext("pitch/step"), int(n.findtext("pitch/alter") or 0), int(n.findtext("pitch/octave")))
        for n in measure.findall("note")
    ]


def _clef(measure):
    c = measure.find("attributes/clef")
    return (c.findtext("sign"), c.findtext("line"), c.findtext("clef-octave-change"))


def _hades(misread_measure):
    return {"Had.": [
        _measure([_note("C", 2, 1)], clef=BASS_8VB, fifths=4),
        _measure([_note("E", 2)]),
        misread_measure,
        _measure([_note("C", 2, 1)], clef=BASS_8VB),
    ]}


class TestRepairMisreadClefs:
    def test_alto_read_of_a_bass_8vb_staff_is_reread_by_staff_position(self):
        # Chant, Hades: "keep your head" sits in the 2nd and 3rd spaces of a bass
        # clef (8vb) in E major -> C#3 / E3 written, C#2 / E2 sounding. homr read the
        # clef as alto, so the same noteheads came back as B3 / D#4.
        parts = _hades(_measure([_note("B", 3), _note("D", 4, 1)], clef=ALTO))
        out = repair_misread_clefs(parts)
        fixed = out["Had."][2]
        assert _pitches(fixed) == [("C", 1, 2), ("E", 0, 2)]
        assert _clef(fixed) == BASS_8VB

    def test_printed_accidental_survives_the_reread(self):
        # E major. A natural sign on the middle line: alto read it as C4 natural
        # (against the key's C#). Re-read, it is still a natural on the middle
        # line: D natural, although the key says D#.
        parts = _hades(_measure([_note("C", 4)], clef=ALTO))
        fixed = repair_misread_clefs(parts)["Had."][2]
        assert _pitches(fixed) == [("D", 0, 2)]

    def test_misread_systems_outnumbering_good_ones_still_get_fixed(self):
        parts = {"Had.": [
            _measure([_note("D", 2)], clef=BASS_8VB, fifths=0),
            _measure([_note("C", 4)], clef=ALTO),
            _measure([_note("C", 4)]),
            _measure([_note("C", 4)]),
        ]}
        out = repair_misread_clefs(parts)["Had."]
        assert [_pitches(m) for m in out] == [[("D", 0, 2)]] * 4

    def test_chord_tones_move_with_their_staff(self):
        parts = _hades(_measure([_note("B", 3), _note("D", 4, 1, chord=True)], clef=ALTO))
        fixed = repair_misread_clefs(parts)["Had."][2]
        assert _pitches(fixed) == [("C", 1, 2), ("E", 0, 2)]

    def test_treble_part_rereads_to_treble(self):
        parts = {"Pers.": [
            _measure([_note("A", 4)], clef=TREBLE, fifths=0),
            _measure([_note("C", 5)]),
            _measure([_note("B", 3)], clef=ALTO),  # alto 2nd space -> treble 2nd space A4
        ]}
        fixed = repair_misread_clefs(parts)["Pers."][2]
        assert _pitches(fixed) == [("A", 0, 4)]
        assert _clef(fixed) == TREBLE

    def test_part_written_in_c_clef_throughout_is_left_alone(self):
        parts = {"Viola": [_measure([_note("C", 4)], clef=ALTO, fifths=0), _measure([_note("D", 4)])]}
        out = repair_misread_clefs(parts)
        assert _pitches(out["Viola"][0]) == [("C", 0, 4)]
        assert _clef(out["Viola"][0]) == ALTO

    def test_input_is_not_mutated(self):
        parts = _hades(_measure([_note("B", 3)], clef=ALTO))
        before = [ET.tostring(m) for m in parts["Had."]]
        repair_misread_clefs(copy.copy(parts))
        assert [ET.tostring(m) for m in parts["Had."]] == before
