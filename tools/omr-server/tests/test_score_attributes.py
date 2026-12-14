"""Tests for pipeline.score_attributes — one consistent meter/clef/key story per score."""

import copy
import xml.etree.ElementTree as ET

from pipeline.score_attributes import shared_meter_timeline, unify_score_attributes

TYPE_BY_QUARTERS = {"1": "quarter", "2": "half", "0.5": "eighth", "3": "half.", "4": "whole"}


def _note(token: str) -> ET.Element:
    """'C4:1' = quarter C4, 'r:2' = half rest, 'r:3' = dotted half rest."""
    pitch, quarters = token.split(":")
    note = ET.Element("note")
    if pitch == "r":
        ET.SubElement(note, "rest")
    else:
        p = ET.SubElement(note, "pitch")
        ET.SubElement(p, "step").text = pitch[0]
        ET.SubElement(p, "octave").text = pitch[1:]
    ntype = TYPE_BY_QUARTERS[quarters]
    ET.SubElement(note, "duration").text = str(int(float(quarters) * 2))
    ET.SubElement(note, "type").text = ntype.rstrip(".")
    if ntype.endswith("."):
        ET.SubElement(note, "dot")
    return note


def _measure(notes: str, time=None, clef=None, key=None) -> ET.Element:
    m = ET.Element("measure")
    if time or clef or key:
        attrs = ET.SubElement(m, "attributes")
        ET.SubElement(attrs, "divisions").text = "2"
        if key is not None:
            k = ET.SubElement(attrs, "key")
            ET.SubElement(k, "fifths").text = str(key)
        if time:
            t = ET.SubElement(attrs, "time")
            ET.SubElement(t, "beats").text = time[0]
            ET.SubElement(t, "beat-type").text = time[1]
        if clef:
            c = ET.SubElement(attrs, "clef")
            ET.SubElement(c, "sign").text = clef[0]
            ET.SubElement(c, "line").text = clef[1]
            if len(clef) > 2:
                ET.SubElement(c, "clef-octave-change").text = clef[2]
    for token in notes.split():
        m.append(_note(token))
    return m


def _times(measures):
    return [
        (t.findtext("beats"), t.findtext("beat-type")) if (t := m.find(".//time")) is not None else None
        for m in measures
    ]


def _clefs(measures):
    return [
        (c.findtext("sign"), c.findtext("line"), c.findtext("clef-octave-change"))
        if (c := m.find(".//clef")) is not None else None
        for m in measures
    ]


THREE_FOUR = ("3", "4")
FOUR_FOUR = ("4", "4")
BASS_8VB = ("F", "4", "-1")


def _two_voices(voice1: str, voice2: str, time=None) -> ET.Element:
    m = _measure(voice1, time=time)
    backup = ET.SubElement(m, "backup")
    ET.SubElement(backup, "duration").text = str(sum(int(n.findtext("duration")) for n in m.findall("note")))
    for token in voice2.split():
        m.append(_note(token))
    return m


class TestSharedMeterTimeline:
    def test_second_voice_does_not_double_the_bar(self):
        # A divisi staff (two voices) in 3/4 holds 6 quarters of notes in total.
        # Only the main voice is the bar; summing both would back a 6/4 guess.
        parts = {
            "Fates": [
                _two_voices("C4:1 C4:1 C4:1", "A3:1 A3:1 A3:1", time=("6", "4")),
                _two_voices("C4:1 C4:2", "A3:1 A3:2"),
            ],
            "Had": [
                _measure("C3:1 C3:1 C3:1", time=THREE_FOUR),
                _measure("r:3"),
            ],
        }
        assert shared_meter_timeline(parts) == [THREE_FOUR] * 2

    def test_guess_from_rest_only_crop_does_not_switch_meter(self):
        # Hades sings in 3/4 throughout; Eurydice's crop at measure 2 was read as
        # 4/4 because homr had to guess from a bar of whole-measure rests.
        parts = {
            "Had": [
                _measure("C3:1 C3:1 C3:1", time=THREE_FOUR),
                _measure("C3:2 C3:1"),
                _measure("C3:1 C3:2", time=THREE_FOUR),
                _measure("C3:3"),
            ],
            "Eur": [
                _measure("r:3"),
                _measure("r:3"),
                _measure("E4:1 C4:2", time=FOUR_FOUR),
                _measure("r:3"),
            ],
        }
        assert shared_meter_timeline(parts) == [THREE_FOUR] * 4

    def test_meter_change_backed_by_note_content_is_kept(self):
        parts = {
            "Had": [
                _measure("C3:1 C3:2", time=THREE_FOUR),
                _measure("C3:2 C3:2", time=FOUR_FOUR),
                _measure("C3:1 C3:1 C3:2"),
            ],
            "Eur": [
                _measure("r:3", time=THREE_FOUR),
                _measure("E4:2 E4:2", time=FOUR_FOUR),
                _measure("r:3"),
            ],
        }
        assert shared_meter_timeline(parts) == [THREE_FOUR, FOUR_FOUR, FOUR_FOUR]

    def test_single_part_rest_only_crop_keeps_running_meter(self):
        # homr sizes whole-measure rests to its guess, so a guessed-4/4 crop of
        # rests holds whole rests: they must not count as evidence for 4/4.
        parts = {
            "Had": [
                _measure("C3:1 C3:2", time=THREE_FOUR),
                _measure("r:4", time=FOUR_FOUR),
                _measure("r:4"),
                _measure("C3:3", time=THREE_FOUR),
            ]
        }
        assert shared_meter_timeline(parts) == [THREE_FOUR] * 4

    def test_measures_before_first_declaration_take_the_first_meter(self):
        parts = {
            "Eur": [_measure("r:3"), _measure("E4:1 E4:2", time=THREE_FOUR)],
        }
        assert shared_meter_timeline(parts) == [THREE_FOUR, THREE_FOUR]

    def test_no_time_anywhere_gives_unknown_meter(self):
        parts = {"Had": [_measure("C3:1"), _measure("C3:1")]}
        assert shared_meter_timeline(parts) == [None, None]


class TestUnifyScoreAttributes:
    def test_every_part_declares_the_shared_meter_only_where_it_changes(self):
        parts = {
            "Had": [
                _measure("C3:1 C3:2", time=THREE_FOUR, clef=BASS_8VB, key=-3),
                _measure("C3:3", time=THREE_FOUR, clef=BASS_8VB, key=-3),
                _measure("C3:2 C3:2", time=FOUR_FOUR, clef=BASS_8VB, key=-3),
            ],
            "Eur": [
                _measure("r:3"),
                _measure("E4:3", time=FOUR_FOUR, clef=("G", "2"), key=-3),
                _measure("E4:2 E4:2"),
            ],
        }
        out = unify_score_attributes(parts)
        assert _times(out["Had"]) == [THREE_FOUR, None, FOUR_FOUR]
        assert _times(out["Eur"]) == [THREE_FOUR, None, FOUR_FOUR]

    def test_restated_clef_and_key_are_dropped_but_real_changes_stay(self):
        parts = {
            "Had": [
                _measure("C3:3", time=THREE_FOUR, clef=BASS_8VB, key=-3),
                _measure("C3:3", time=THREE_FOUR, clef=BASS_8VB, key=-3),
                _measure("C4:3", time=THREE_FOUR, clef=("G", "2"), key=-3),
            ]
        }
        out = unify_score_attributes(parts)["Had"]
        assert _clefs(out) == [BASS_8VB, None, ("G", "2", None)]
        assert [m.find(".//key") is not None for m in out] == [True, False, False]

    def test_first_clef_and_key_move_to_measure_one_of_a_late_entering_part(self):
        # Eurydice enters at measure 3; measures 1-2 are rest padding without
        # attributes, which would otherwise render in a default treble clef, C major.
        parts = {
            "Had": [_measure("C3:3", time=THREE_FOUR) for _ in range(3)],
            "Eur": [
                _measure("r:3"),
                _measure("r:3"),
                _measure("E4:3", time=THREE_FOUR, clef=BASS_8VB, key=-3),
            ],
        }
        out = unify_score_attributes(copy.deepcopy(parts))["Eur"]
        assert _clefs(out) == [BASS_8VB, None, None]
        assert out[0].find(".//key/fifths").text == "-3"
        assert out[2].find(".//key") is None

    def test_attribute_children_keep_musicxml_order(self):
        parts = {
            "Eur": [
                _measure("r:3"),
                _measure("E4:3", time=THREE_FOUR, clef=("G", "2"), key=-3),
            ]
        }
        out = unify_score_attributes(parts)["Eur"]
        tags = [child.tag for child in out[0].find("attributes")]
        assert tags == ["key", "time", "clef"]

    def test_input_is_not_mutated(self):
        parts = {
            "Had": [
                _measure("C3:3", time=THREE_FOUR, clef=BASS_8VB, key=-3),
                _measure("r:3", time=FOUR_FOUR, clef=BASS_8VB, key=-3),
            ]
        }
        before = [ET.tostring(m) for m in parts["Had"]]
        unify_score_attributes(parts)
        assert [ET.tostring(m) for m in parts["Had"]] == before
