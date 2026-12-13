"""Tests for page-level parallelism in run_vocal_score_pipeline."""

import threading
import xml.etree.ElementTree as ET
from unittest.mock import patch

from omr_queue.vocal_pipeline import run_vocal_score_pipeline


def _measure(text="m"):
    m = ET.Element("measure")
    n = ET.SubElement(m, "note")
    p = ET.SubElement(n, "pitch")
    ET.SubElement(p, "step").text = "C"
    ET.SubElement(p, "octave").text = "4"
    ET.SubElement(n, "duration").text = "4"
    return m


class TestPageParallelism:
    def test_pages_processed_concurrently(self):
        """Two slow pages must overlap in time (parallel), not run back-to-back."""
        active = []
        peak = []
        lock = threading.Lock()

        def fake_page(png_path, tmp_dir, sys_offset):
            with lock:
                active.append(png_path)
                peak.append(len(active))
            import time
            time.sleep(0.15)
            with lock:
                active.remove(png_path)
            return {"Herm.": {0: [_measure()]}}, [0]

        with patch("omr_queue.vocal_pipeline._process_vocal_page", side_effect=fake_page):
            run_vocal_score_pipeline([["p1.png", "p2.png"]], "/tmp", "T")

        assert max(peak) >= 2, f"pages ran sequentially (peak concurrency {max(peak)})"

    def test_system_offsets_renumbered_in_page_order(self):
        """Global system indices must follow page order regardless of completion order."""
        def fake_page(png_path, tmp_dir, sys_offset):
            import time
            if png_path == "p1.png":
                time.sleep(0.2)  # page 1 finishes LAST
                return {"Herm.": {0: [_measure()], 1: [_measure()]}}, [0, 1]
            return {"Herm.": {0: [_measure(), _measure()]}}, [0]

        with patch("omr_queue.vocal_pipeline._process_vocal_page", side_effect=fake_page):
            xml = run_vocal_score_pipeline([["p1.png", "p2.png"]], "/tmp", "T")

        root = ET.fromstring(xml)
        part = root.find(".//part")
        measures = part.findall("measure")
        # page1: sys0 (1 measure) + sys1 (1 measure), page2: sys2 (2 measures) = 4 total in order
        assert len(measures) == 4

    def test_offsets_accumulate_across_pages(self):
        calls = []

        def fake_page(png_path, tmp_dir, sys_offset):
            calls.append(sys_offset)
            return {"A": {0: [_measure()]}}, [0]

        with patch("omr_queue.vocal_pipeline._process_vocal_page", side_effect=fake_page):
            run_vocal_score_pipeline([["p1.png", "p2.png", "p3.png"]], "/tmp", "T")

        # pages get LOCAL offsets now (renumbering is post-hoc) — all zero
        assert calls == [0, 0, 0]


def _timed_measure(step, octave, quarters_each, time=None):
    """A measure of quarter notes; `time` adds an <attributes><time> like a homr crop."""
    m = ET.Element("measure")
    if time:
        attrs = ET.SubElement(m, "attributes")
        ET.SubElement(attrs, "divisions").text = "1"
        t = ET.SubElement(attrs, "time")
        ET.SubElement(t, "beats").text = time[0]
        ET.SubElement(t, "beat-type").text = time[1]
    for _ in range(quarters_each):
        n = ET.SubElement(m, "note")
        p = ET.SubElement(n, "pitch")
        ET.SubElement(p, "step").text = step
        ET.SubElement(p, "octave").text = octave
        ET.SubElement(n, "duration").text = "1"
        ET.SubElement(n, "type").text = "quarter"
    return m


class TestSharedMeter:
    def test_a_crop_that_guessed_4_4_does_not_split_the_parts(self):
        """Both parts sing 3/4; one crop came back as 4/4. Every bar must stay 3 beats."""
        def fake_page(png_path, tmp_dir, sys_offset):
            return {
                "Had.": {0: [_timed_measure("C", "3", 3, time=("3", "4")), _timed_measure("C", "3", 3)]},
                "Eur.": {0: [_timed_measure("E", "4", 3, time=("4", "4")), _timed_measure("E", "4", 3)]},
            }, [0]

        with patch("omr_queue.vocal_pipeline._process_vocal_page", side_effect=fake_page):
            xml = run_vocal_score_pipeline([["p1.png"]], "/tmp", "T")

        root = ET.fromstring(xml.split("?>", 1)[-1].split(">", 1)[-1])
        times = {(t.findtext("beats"), t.findtext("beat-type")) for t in root.iter("time")}
        assert times == {("3", "4")}
        for part in root.findall("part"):
            assert part.find("measure/attributes/time") is not None, part.get("id")


class TestOnePartPerCharacter:
    def test_full_name_then_abbreviation_is_one_part(self):
        """Page 1 labels the staff "Hades", page 2 "Had.": one Hades part, both pages in it."""
        def fake_page(png_path, tmp_dir, sys_offset):
            label = "Hades" if png_path == "p1.png" else "Had."
            step = "C" if png_path == "p1.png" else "D"
            return {label: {0: [_timed_measure(step, "3", 3, time=("3", "4"))]}}, [0]

        with patch("omr_queue.vocal_pipeline._process_vocal_page", side_effect=fake_page):
            xml = run_vocal_score_pipeline([["p1.png", "p2.png"]], "/tmp", "T")

        root = ET.fromstring(xml.split("?>", 1)[-1].split(">", 1)[-1])
        assert [sp.findtext("part-name") for sp in root.iter("score-part")] == ["Hades"]  # tie -> longer
        assert [s.text for s in root.iter("step")] == ["C"] * 3 + ["D"] * 3


def _with_clef(measure, sign, line, octave_change=None):
    attrs = measure.find("attributes")
    if attrs is None:
        attrs = ET.Element("attributes")
        measure.insert(0, attrs)
    clef = ET.SubElement(attrs, "clef")
    ET.SubElement(clef, "sign").text = sign
    ET.SubElement(clef, "line").text = line
    if octave_change:
        ET.SubElement(clef, "clef-octave-change").text = octave_change
    return measure


class TestMisreadClef:
    def test_alto_clef_system_in_a_bass_part_is_reread(self):
        """Two Hades systems; homr read the second one's bass-8vb clef as alto."""
        def fake_page(png_path, tmp_dir, sys_offset):
            return {"Had.": {
                0: [_with_clef(_timed_measure("D", "2", 3, time=("3", "4")), "F", "4", "-1")],
                1: [_with_clef(_timed_measure("C", "4", 3, time=("3", "4")), "C", "3")],
            }}, [0, 1]

        with patch("omr_queue.vocal_pipeline._process_vocal_page", side_effect=fake_page):
            xml = run_vocal_score_pipeline([["p1.png"]], "/tmp", "T")

        root = ET.fromstring(xml.split("?>", 1)[-1].split(">", 1)[-1])
        # alto middle line C4 -> bass middle line D3, sounding D2 under the 8vb clef
        assert {(p.findtext("step"), p.findtext("octave")) for p in root.iter("pitch")} == {("D", "2")}
        assert {c.findtext("sign") for c in root.iter("clef")} == {"F"}
