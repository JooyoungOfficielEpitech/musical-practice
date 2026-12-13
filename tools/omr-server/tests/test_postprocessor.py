"""Tests for pipeline.postprocessor — MusicXML post-processing."""

import xml.etree.ElementTree as ET

import pytest

from pipeline.postprocessor import (
    apply_tempo_mark,
    fill_empty_measures,
    inject_tempo,
    make_rest_measure,
    postprocess,
    strip_repeats,
    pitch_to_midi,
    note_to_midi,
)

# ── Fixtures ────────────────────────────────────────────────────────────

SIMPLE_XML = """\
<?xml version='1.0' encoding='utf-8'?>
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Test</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions></attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>half</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""

XML_WITH_REPEAT = """\
<?xml version='1.0' encoding='utf-8'?>
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Test</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <barline location="left"><bar-style>heavy-light</bar-style><repeat direction="forward"/></barline>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration></note>
    </measure>
    <measure number="2">
      <barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration></note>
    </measure>
  </part>
</score-partwise>"""

XML_WITH_EMPTY_MEASURE = """\
<?xml version='1.0' encoding='utf-8'?>
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Test</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions></attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration></note>
    </measure>
    <measure number="2">
    </measure>
  </part>
</score-partwise>"""


# ── Tests ────────────────────────────────────────────────────────────────

class TestPitchHelpers:
    def test_pitch_to_midi_middle_c(self):
        assert pitch_to_midi("C", 4) == 60

    def test_pitch_to_midi_a4(self):
        assert pitch_to_midi("A", 4) == 69

    def test_note_to_midi_parses_pitch_element(self):
        note_xml = "<note><pitch><step>C</step><octave>4</octave></pitch></note>"
        note = ET.fromstring(note_xml)
        assert note_to_midi(note) == 60

    def test_note_to_midi_returns_none_for_rest(self):
        note_xml = "<note><rest/><duration>4</duration></note>"
        note = ET.fromstring(note_xml)
        assert note_to_midi(note) is None


class TestMakeRestMeasure:
    def test_returns_measure_element(self):
        m = make_rest_measure()
        assert m.tag == "measure"

    def test_contains_rest_note(self):
        m = make_rest_measure()
        notes = m.findall("note")
        assert len(notes) == 1
        assert notes[0].find("rest") is not None

    def test_duration_matches_divisions(self):
        m = make_rest_measure(divisions=4)
        dur = m.find(".//duration")
        assert dur is not None
        assert int(dur.text) == 16  # 4 * 4


class TestStripRepeats:
    def test_removes_repeat_barlines(self):
        root = ET.fromstring(XML_WITH_REPEAT)
        strip_repeats(root)
        repeats = root.findall(".//repeat")
        assert len(repeats) == 0

    def test_no_op_on_xml_without_repeats(self):
        root = ET.fromstring(SIMPLE_XML)
        strip_repeats(root)  # Should not raise
        measures = root.findall(".//measure")
        assert len(measures) == 2


TWO_PART_XML = """\
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 3.1 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">
<score-partwise version="3.1">
  <part-list>
    <score-part id="P1"><part-name>Eur.</part-name></score-part>
    <score-part id="P2"><part-name>Had.</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>half</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""

QUARTER_133 = {"beat_unit": "quarter", "tempo_bpm": 133, "sound_tempo": 133}
HALF_94 = {"beat_unit": "half", "tempo_bpm": 94, "sound_tempo": 188}
DOTTED_QUARTER_94 = {"beat_unit": "dotted_quarter", "tempo_bpm": 94, "sound_tempo": 141}


def _first_measure_children(root, part_id):
    part = [p for p in root.findall("part") if p.get("id") == part_id][0]
    return [c.tag for c in part.find("measure")]


class TestInjectTempo:
    def test_requires_an_explicit_mark(self):
        """No default tempo: a missing mark must never turn into a made-up one."""
        root = ET.fromstring(SIMPLE_XML)
        with pytest.raises(TypeError):
            inject_tempo(root)

    def test_every_part_gets_sound_and_metronome(self):
        root = ET.fromstring(TWO_PART_XML.split("\n", 2)[2])
        inject_tempo(root, HALF_94)
        for part in root.findall("part"):
            direction = part.find("measure/direction")
            assert direction.find("sound").get("tempo") == "188"
            metro = direction.find("direction-type/metronome")
            assert metro.findtext("beat-unit") == "half"
            assert metro.findtext("per-minute") == "94"
            assert metro.find("beat-unit-dot") is None

    def test_direction_precedes_the_first_note(self):
        root = ET.fromstring(TWO_PART_XML.split("\n", 2)[2])
        inject_tempo(root, QUARTER_133)
        assert _first_measure_children(root, "P1") == ["attributes", "direction", "note"]
        assert _first_measure_children(root, "P2") == ["direction", "note"]

    def test_dotted_unit_writes_beat_unit_dot(self):
        root = ET.fromstring(SIMPLE_XML)
        inject_tempo(root, DOTTED_QUARTER_94)
        metro = root.find(".//metronome")
        assert metro.findtext("beat-unit") == "quarter"
        assert metro.find("beat-unit-dot") is not None
        assert root.find(".//sound").get("tempo") == "141"

    def test_does_not_double_inject(self):
        root = ET.fromstring(SIMPLE_XML)
        inject_tempo(root, QUARTER_133)
        inject_tempo(root, QUARTER_133)
        assert len([s for s in root.iter("sound") if s.get("tempo")]) == 1

    def test_does_not_inject_when_tempo_already_exists(self):
        xml_with_tempo = """\
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Test</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions></attributes>
      <direction><sound tempo="133"/></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
        root = ET.fromstring(xml_with_tempo)
        inject_tempo(root, HALF_94)
        assert [s.get("tempo") for s in root.iter("sound")] == ["133"]


class TestApplyTempoMark:
    def test_no_mark_returns_input_unchanged(self):
        assert apply_tempo_mark(TWO_PART_XML, None) == TWO_PART_XML

    def test_keeps_xml_declaration_and_doctype(self):
        out = apply_tempo_mark(TWO_PART_XML, QUARTER_133)
        assert out.startswith('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE score-partwise')
        root = ET.fromstring(out.split("\n", 2)[2])
        assert [s.get("tempo") for s in root.iter("sound")] == ["133", "133"]

    def test_unparseable_xml_is_returned_as_is(self):
        broken = "<score-partwise><part>"
        assert apply_tempo_mark(broken, QUARTER_133) == broken


class TestFillEmptyMeasures:
    def test_fills_empty_measure_with_rest(self):
        root = ET.fromstring(XML_WITH_EMPTY_MEASURE)
        fill_empty_measures(root)
        measures = root.findall(".//measure")
        for m in measures:
            assert len(m.findall("note")) > 0, f"Measure {m.get('number')} still empty"

    def test_does_not_modify_measures_with_notes(self):
        root = ET.fromstring(SIMPLE_XML)
        fill_empty_measures(root)
        measures = root.findall(".//measure")
        assert len(measures) == 2


class TestPostprocess:
    def test_returns_string(self):
        result = postprocess(SIMPLE_XML)
        assert isinstance(result, str)

    def test_output_is_valid_xml(self):
        result = postprocess(SIMPLE_XML)
        root = ET.fromstring(result)
        assert root.tag == "score-partwise"

    def test_invalid_xml_returns_input_unchanged(self):
        bad_xml = "not xml at all"
        result = postprocess(bad_xml)
        assert result == bad_xml

    def test_strips_repeats(self):
        """postprocess should strip repeats (but no longer injects fabricated tempo)."""
        result = postprocess(XML_WITH_REPEAT)
        root = ET.fromstring(result)
        assert len(root.findall(".//repeat")) == 0

    def test_postprocess_preserves_existing_tempo(self):
        """postprocess should not fabricate tempo=94 if score already has a tempo."""
        xml_with_tempo = """\
<?xml version='1.0' encoding='utf-8'?>
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Test</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions></attributes>
      <direction><sound tempo="133"/></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
        result = postprocess(xml_with_tempo)
        root = ET.fromstring(result)
        sound = root.find(".//sound[@tempo]")
        assert sound is not None
        assert sound.get("tempo") == "133", f"Expected tempo=133 but got {sound.get('tempo')}"

    def test_postprocess_no_fabricated_tempo_for_missing(self):
        """postprocess should NOT inject fabricated tempo when none exists."""
        # Key fix: when tempo is missing, don't fabricate one (let app use default 100)
        xml_no_tempo = """\
<?xml version='1.0' encoding='utf-8'?>
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Test</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions></attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
        result = postprocess(xml_no_tempo)
        root = ET.fromstring(result)
        # Should NOT have a tempo
        sound = root.find(".//sound[@tempo]")
        assert sound is None, "postprocess should not fabricate a tempo when missing"

    def test_postprocess_leaves_repeated_notes_across_barline_untied(self):
        """homr 1.0 reads printed ties itself. Same pitch on both sides of a
        barline is usually a re-sung note ("Hey, | why"), so adding a tie by
        pitch alone silences the second syllable."""
        result = postprocess(XML_UNTIED_CROSS_BARLINE)
        root = ET.fromstring(result)
        assert root.findall(".//tie") == []
        assert root.findall(".//tied") == []


# ── Repeated-note fixture ────────────────────────────────────────────────

# Two C4 whole notes across a barline — no ties yet (divisions=1 so whole=1 beat
# for simplicity; time sig 1/1 so each measure is exactly filled by one whole note).
XML_UNTIED_CROSS_BARLINE = """\
<?xml version='1.0' encoding='utf-8'?>
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Test</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <time><beats>1</beats><beat-type>1</beat-type></time>
      </attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
