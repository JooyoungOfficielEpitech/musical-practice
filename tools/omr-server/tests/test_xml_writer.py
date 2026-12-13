"""Tests for io.xml_writer — MusicXML file I/O and page merging."""

import os
import tempfile
import xml.etree.ElementTree as ET

from omr_io.xml_writer import load_part, combine_parts, merge_pages


def _write_simple_musicxml(path: str, part_name: str = "Voice", n_measures: int = 2) -> None:
    """Write a minimal MusicXML file for testing."""
    root = ET.Element("score-partwise")
    root.set("version", "3.1")
    pl = ET.SubElement(root, "part-list")
    sp = ET.SubElement(pl, "score-part")
    sp.set("id", "P1")
    ET.SubElement(sp, "part-name").text = part_name
    part = ET.SubElement(root, "part")
    part.set("id", "P1")
    for i in range(n_measures):
        m = ET.SubElement(part, "measure")
        m.set("number", str(i + 1))
        if i == 0:
            attrs = ET.SubElement(m, "attributes")
            ET.SubElement(attrs, "divisions").text = "2"
        note = ET.SubElement(m, "note")
        ET.SubElement(note, "rest")
        ET.SubElement(note, "duration").text = "8"
        ET.SubElement(note, "type").text = "whole"
    tree = ET.ElementTree(root)
    tree.write(path, encoding="unicode", xml_declaration=True)


class TestLoadPart:
    def test_returns_measures_and_divisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "test.musicxml")
            _write_simple_musicxml(path, n_measures=3)
            measures, divisions = load_part(path)
            assert len(measures) == 3
            assert isinstance(divisions, int)
            assert divisions > 0

    def test_divisions_parsed_from_attributes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "test.musicxml")
            _write_simple_musicxml(path, n_measures=2)
            _, divisions = load_part(path)
            assert divisions == 2


class TestCombineParts:
    def test_single_part_produces_valid_xml(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "input.musicxml")
            out = os.path.join(tmp, "combined.musicxml")
            _write_simple_musicxml(path, n_measures=3)
            measures, divisions = load_part(path)
            combine_parts([(measures, divisions)], out)
            assert os.path.exists(out)
            root = ET.parse(out).getroot()
            assert root.tag == "score-partwise"

    def test_combined_has_correct_measure_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "p1.musicxml")
            out = os.path.join(tmp, "combined.musicxml")
            _write_simple_musicxml(p1, n_measures=4)
            measures, divisions = load_part(p1)
            combine_parts([(measures, divisions)], out)
            root = ET.parse(out).getroot()
            assert len(root.findall(".//measure")) == 4


class TestMergePages:
    def _make_measures(self, n: int = 2) -> list[ET.Element]:
        measures = []
        for i in range(n):
            m = ET.Element("measure")
            m.set("number", str(i + 1))
            note = ET.SubElement(m, "note")
            ET.SubElement(note, "rest")
            ET.SubElement(note, "duration").text = "8"
            measures.append(m)
        return measures

    def _make_measures_with_time_change(self) -> list[ET.Element]:
        """Create measures where measure 2 has a time signature change to 3/4."""
        measures = []

        # Measure 1: 4/4 with C clef
        m1 = ET.Element("measure")
        m1.set("number", "1")
        attrs1 = ET.SubElement(m1, "attributes")
        ET.SubElement(attrs1, "divisions").text = "2"
        time1 = ET.SubElement(attrs1, "time")
        ET.SubElement(time1, "beats").text = "4"
        ET.SubElement(time1, "beat-type").text = "4"
        clef1 = ET.SubElement(attrs1, "clef")
        ET.SubElement(clef1, "sign").text = "G"
        ET.SubElement(clef1, "line").text = "2"
        note = ET.SubElement(m1, "note")
        ET.SubElement(note, "rest")
        ET.SubElement(note, "duration").text = "8"
        measures.append(m1)

        # Measure 2: 3/4 (time signature change)
        m2 = ET.Element("measure")
        m2.set("number", "2")
        attrs2 = ET.SubElement(m2, "attributes")
        time2 = ET.SubElement(attrs2, "time")
        ET.SubElement(time2, "beats").text = "3"
        ET.SubElement(time2, "beat-type").text = "4"
        note2 = ET.SubElement(m2, "note")
        ET.SubElement(note2, "rest")
        ET.SubElement(note2, "duration").text = "6"
        measures.append(m2)

        # Measure 3: back to 4/4
        m3 = ET.Element("measure")
        m3.set("number", "3")
        attrs3 = ET.SubElement(m3, "attributes")
        time3 = ET.SubElement(attrs3, "time")
        ET.SubElement(time3, "beats").text = "4"
        ET.SubElement(time3, "beat-type").text = "4"
        note3 = ET.SubElement(m3, "note")
        ET.SubElement(note3, "rest")
        ET.SubElement(note3, "duration").text = "8"
        measures.append(m3)

        return measures

    def test_returns_valid_xml_string(self):
        result = merge_pages([self._make_measures(3)])
        root = ET.fromstring(result)
        assert root.tag == "score-partwise"

    def test_merges_measures_from_multiple_pages(self):
        result = merge_pages([self._make_measures(3), self._make_measures(2)])
        root = ET.fromstring(result)
        assert len(root.findall(".//measure")) == 5

    def test_measure_numbers_sequential(self):
        result = merge_pages([self._make_measures(3)])
        root = ET.fromstring(result)
        for i, m in enumerate(root.findall(".//measure"), 1):
            assert m.get("number") == str(i)

    def test_preserves_time_signature_changes(self):
        """merge_pages should preserve time signature changes in non-first measures."""
        measures = self._make_measures_with_time_change()
        result = merge_pages([measures])
        root = ET.fromstring(result)

        all_measures = root.findall(".//measure")
        assert len(all_measures) == 3

        # Measure 2 should still have its time signature change (3/4)
        m2 = all_measures[1]
        time_sig = m2.find(".//time")
        assert time_sig is not None, "Measure 2 should have time signature"
        beats = time_sig.findtext("beats")
        beat_type = time_sig.findtext("beat-type")
        assert beats == "3" and beat_type == "4", f"Expected 3/4 in measure 2, got {beats}/{beat_type}"


