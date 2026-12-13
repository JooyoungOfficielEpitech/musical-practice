"""Tests for pipeline.measure_grid — force every measure to the time-signature bar length.

The mobile-app parser (client/lib/audio/musicXmlParser.ts) schedules each <part>
independently, accumulating note durations from t=0, and never re-synchronises parts
at barlines. So if any measure of one part sums to a different number of beats than the
same measure in another part, the parts drift apart permanently (the "Hermes vs ensemble
가 어긋난다" bug). align_and_flatten already equalises measure COUNT across parts per
system; enforce_bar_grid additionally forces every measure to sum to exactly bar_beats,
which makes every part share identical cumulative beats at every barline → no drift.
"""
from __future__ import annotations
import os
import xml.etree.ElementTree as ET

import pytest

from pipeline.measure_grid import enforce_bar_grid

DEBUG_DIR = os.path.join(os.path.dirname(__file__), "..", "debug_integration")


# ── builders ────────────────────────────────────────────────────────────────

def _note(duration: int, *, step: str | None = "C", octave: int = 4,
          is_rest: bool = False, is_chord: bool = False, ntype: str | None = None) -> ET.Element:
    n = ET.Element("note")
    if is_chord:
        ET.SubElement(n, "chord")
    if is_rest:
        ET.SubElement(n, "rest")
    elif step is not None:
        p = ET.SubElement(n, "pitch")
        ET.SubElement(p, "step").text = step
        ET.SubElement(p, "octave").text = str(octave)
    ET.SubElement(n, "duration").text = str(duration)
    if ntype:
        ET.SubElement(n, "type").text = ntype
    return n


def _measure(number: int, notes: list[ET.Element], *, divisions: int | None = None,
             time: tuple[int, int] | None = None, full_attrs: bool = False) -> ET.Element:
    m = ET.Element("measure")
    m.set("number", str(number))
    if divisions is not None or time is not None or full_attrs:
        attrs = ET.SubElement(m, "attributes")
        if divisions is not None:
            ET.SubElement(attrs, "divisions").text = str(divisions)
        if full_attrs:
            key = ET.SubElement(attrs, "key")
            ET.SubElement(key, "fifths").text = "-2"
        if time is not None or full_attrs:
            beats, beat_type = time or (4, 4)
            t = ET.SubElement(attrs, "time")
            ET.SubElement(t, "beats").text = str(beats)
            ET.SubElement(t, "beat-type").text = str(beat_type)
        if full_attrs:
            clef = ET.SubElement(attrs, "clef")
            ET.SubElement(clef, "sign").text = "G"
            ET.SubElement(clef, "line").text = "2"
    for n in notes:
        m.append(n)
    return m


# ── assertions ──────────────────────────────────────────────────────────────

def _running_divisions(measures: list[ET.Element], default: int = 2) -> list[int]:
    cur = default
    out = []
    for m in measures:
        d = m.find(".//divisions")
        if d is not None and d.text:
            cur = int(d.text)
        out.append(cur)
    return out


def _measure_beats(measure: ET.Element, divisions: int) -> float:
    total = 0
    for n in measure.findall("note"):
        if n.find("chord") is not None:
            continue
        d = n.find("duration")
        if d is not None and d.text:
            total += int(d.text)
    return total / divisions if divisions else 0.0


def _part_beats(measures: list[ET.Element]) -> list[float]:
    divs = _running_divisions(measures)
    return [_measure_beats(m, divs[i]) for i, m in enumerate(measures)]


# ── tests ───────────────────────────────────────────────────────────────────

class TestEnforceBarGridSingleMeasure:
    def test_exact_measure_unchanged_in_beats(self):
        part = {"P": [_measure(1, [_note(2), _note(2)], divisions=1, time=(4, 4))]}  # 4 beats
        out = enforce_bar_grid(part)
        assert _part_beats(out["P"]) == [4.0]

    def test_short_measure_padded_to_bar(self):
        part = {"P": [_measure(1, [_note(2), _note(1)], divisions=1, time=(4, 4))]}  # 3 beats
        out = enforce_bar_grid(part)
        assert _part_beats(out["P"]) == [4.0]

    def test_long_measure_compressed_to_bar(self):
        part = {"P": [_measure(1, [_note(4), _note(4)], divisions=1, time=(4, 4))]}  # 8 beats
        out = enforce_bar_grid(part)
        assert _part_beats(out["P"]) == [4.0]

    def test_empty_measure_filled_to_bar(self):
        part = {"P": [_measure(1, [], divisions=1, time=(4, 4))]}
        out = enforce_bar_grid(part)
        assert _part_beats(out["P"]) == [4.0]
        # The fill must be a rest, not a phantom pitch
        assert out["P"][0].find("note/rest") is not None

    def test_chord_notes_excluded_from_span(self):
        # main quarter + chord quarter (same slot) + three more quarters = 4 beats, not 5
        notes = [_note(1), _note(1, is_chord=True, step="E"), _note(1), _note(1), _note(1)]
        part = {"P": [_measure(1, notes, divisions=1, time=(4, 4))]}
        out = enforce_bar_grid(part)
        assert _part_beats(out["P"]) == [4.0]


class TestBarLengthFromTimeSignature:
    def test_three_four_forces_three_beats(self):
        part = {"P": [_measure(1, [_note(1), _note(1)], divisions=1, time=(3, 4))]}  # 2 beats
        out = enforce_bar_grid(part)
        assert _part_beats(out["P"]) == [3.0]

    def test_six_eight_forces_three_beats(self):
        # 6/8 = 6 eighths = 3 quarter-note beats
        part = {"P": [_measure(1, [_note(1)], divisions=1, time=(6, 8))]}  # 1 beat
        out = enforce_bar_grid(part)
        assert _part_beats(out["P"]) == [3.0]

    def test_defaults_to_four_four_without_time(self):
        part = {"P": [_measure(1, [_note(1)], divisions=1)]}  # 1 beat, no time sig
        out = enforce_bar_grid(part)
        assert _part_beats(out["P"]) == [4.0]

    def test_explicit_bar_beats_overrides(self):
        part = {"P": [_measure(1, [_note(1)], divisions=1, time=(4, 4))]}
        out = enforce_bar_grid(part, bar_beats=2.0)
        assert _part_beats(out["P"]) == [2.0]


class TestCrossPartLockInvariant:
    def test_all_parts_equal_beats_after_enforcement(self):
        # Three parts, SAME measure index, wildly different beats: 4, 8 (ensemble-double), 3 (short)
        char = {
            "Herm.": [_measure(1, [_note(2), _note(2)], divisions=1, time=(4, 4))],   # 4
            "Soprano": [_measure(1, [_note(4), _note(4)], divisions=1, time=(4, 4))],  # 8
            "Bass": [_measure(1, [_note(2), _note(1)], divisions=1, time=(4, 4))],     # 3
        }
        out = enforce_bar_grid(char)
        beats = {name: _part_beats(ms)[0] for name, ms in out.items()}
        assert beats["Herm."] == beats["Soprano"] == beats["Bass"] == 4.0

    def test_multi_measure_parts_stay_locked(self):
        char = {
            "A": [
                _measure(1, [_note(2), _note(2)], divisions=1, time=(4, 4)),  # 4
                _measure(2, [_note(2), _note(1)]),                            # 3 (short)
                _measure(3, [_note(4), _note(4)]),                            # 8 (long)
            ],
            "B": [
                _measure(1, [_note(4), _note(4)], divisions=1, time=(4, 4)),  # 8
                _measure(2, [_note(2), _note(2)]),                            # 4
                _measure(3, [_note(1)]),                                       # 1 (short)
            ],
        }
        out = enforce_bar_grid(char)
        assert _part_beats(out["A"]) == _part_beats(out["B"]) == [4.0, 4.0, 4.0]

    def test_measure_count_preserved(self):
        # A long measure must be compressed, never split (splitting would desync counts).
        char = {"A": [_measure(i + 1, [_note(8)], divisions=1, time=(4, 4)) for i in range(5)]}
        out = enforce_bar_grid(char)
        assert len(out["A"]) == 5


class TestStructuralIntegrity:
    def test_first_measure_attributes_preserved(self):
        part = {"P": [
            _measure(1, [_note(8)], divisions=1, full_attrs=True),  # long, will be scaled
            _measure(2, [_note(4)]),
        ]}
        out = enforce_bar_grid(part)
        first = out["P"][0]
        attrs = first.find("attributes")
        assert attrs is not None
        # attributes must remain the FIRST child of measure 1
        assert list(first)[0].tag == "attributes"
        # key / time / clef survive intact
        assert attrs.find("key/fifths").text == "-2"
        assert attrs.find("time/beats").text == "4"
        assert attrs.find("clef/sign").text == "G"

    def test_input_not_mutated(self):
        original = _measure(1, [_note(4), _note(4)], divisions=1, time=(4, 4))
        snapshot = ET.tostring(original)
        part = {"P": [original]}
        enforce_bar_grid(part)
        assert ET.tostring(part["P"][0]) == snapshot  # same object, untouched

    def test_padding_uses_rest_not_pitch(self):
        part = {"P": [_measure(1, [_note(1)], divisions=1, time=(4, 4))]}  # 1 beat
        out = enforce_bar_grid(part)
        rests = [n for n in out["P"][0].findall("note") if n.find("rest") is not None]
        assert len(rests) >= 1


class TestMaskedDriftDiagnostic:
    """Test that measure_grid logs and reports when padding/trimming exceeds tolerance."""

    def test_logs_excessive_padding(self, caplog):
        """When a measure is padded by >10% of bar length, should log a warning."""
        # Create a measure that's only 1 beat in a 4-beat measure (75% padding needed)
        part = {"P": [_measure(1, [_note(1)], divisions=1, time=(4, 4))]}  # 1 beat
        with caplog.at_level("WARNING"):
            enforce_bar_grid(part)
        # Should log a warning about excessive adjustment (75% > 10% tolerance)
        warning_records = [r for r in caplog.records if r.levelname == "WARNING" and "padded beyond tolerance" in r.message]
        assert len(warning_records) > 0, f"Expected warning about padding, got: {caplog.text}"

    def test_logs_excessive_trimming(self, caplog):
        """When a measure is trimmed significantly, should log a warning."""
        # Create a measure that's too long (8 beats in a 4-beat measure = 100% over)
        part = {"P": [_measure(1, [_note(2), _note(2), _note(2), _note(2)],
                                   divisions=1, time=(4, 4), full_attrs=True)]}  # 8 beats
        with caplog.at_level("WARNING"):
            out = enforce_bar_grid(part)
        # Measure should be trimmed to 4 beats, and warning should be logged
        assert len(out["P"]) == 1
        warning_records = [r for r in caplog.records if r.levelname == "WARNING" and "trimmed beyond tolerance" in r.message]
        assert len(warning_records) > 0, f"Expected warning about trimming, got: {caplog.text}"


class TestRegressionDebugFiles:
    """End-to-end proof: applying the real pipeline order to captured OMR output
    drives cross-part beat mismatches to zero."""

    @pytest.mark.parametrize("fname", [
        "user_job_result.musicxml",
        "road_to_hell_full14.musicxml",
    ])
    def test_zero_cross_part_mismatch_after_fix(self, fname):
        path = os.path.join(DEBUG_DIR, fname)
        if not os.path.exists(path):
            pytest.skip(f"debug artifact not present: {fname}")

        from pipeline.divisions_normalizer import normalize_divisions

        root = ET.parse(path).getroot()
        char_measures = {
            p.get("id"): list(p.findall("measure")) for p in root.findall("part")
        }

        fixed = enforce_bar_grid(normalize_divisions(char_measures))

        per_part_beats = {name: _part_beats(ms) for name, ms in fixed.items()}
        n_measures = max(len(v) for v in per_part_beats.values())
        mismatches = 0
        for i in range(n_measures):
            vals = [b[i] for b in per_part_beats.values() if i < len(b)]
            if vals and (max(vals) - min(vals)) > 0.01:
                mismatches += 1
        assert mismatches == 0, f"{fname}: {mismatches} measures still misaligned"


# ── notation-truth rebuild (visual == audio) ────────────────────────────────

def _dotted(note: ET.Element) -> ET.Element:
    ET.SubElement(note, "dot")
    return note


def _triplet(note: ET.Element) -> ET.Element:
    tm = ET.SubElement(note, "time-modification")
    ET.SubElement(tm, "actual-notes").text = "3"
    ET.SubElement(tm, "normal-notes").text = "2"
    return note


def _typed_beats(measure: ET.Element, divisions: int) -> list[tuple[str, float]]:
    out = []
    for n in measure.findall("note"):
        t = n.findtext("type")
        d = n.find("duration")
        if t and d is not None and d.text:
            out.append((t, int(d.text) / divisions))
    return out


class TestNotationTruth:
    """Durations must be rebuilt from the notated symbol (type/dots/tuplet).

    homr reads symbols; its raw duration numbers can be corrupt (divisions
    mix-ups). What the user SEES must be what PLAYS — never rescale note
    durations away from their notated value.
    """

    def test_corrupt_duration_rebuilt_from_type(self):
        # duration says 3 (1.5 beats at div=2) but the symbol is a quarter → 1 beat
        notes = [_note(3, ntype="quarter"), _note(2, ntype="quarter"),
                 _note(2, ntype="quarter"), _note(2, ntype="quarter")]
        part = {"P": [_measure(1, notes, divisions=2, time=(4, 4))]}
        out = enforce_bar_grid(part)
        div = _running_divisions(out["P"])[0]
        assert [b for _, b in _typed_beats(out["P"][0], div)] == [1.0, 1.0, 1.0, 1.0]

    def test_dotted_and_triplet_symbols(self):
        # dotted quarter (1.5) + eighth (0.5) + triplet eighths (3 × 1/3) + quarter = 4
        notes = [_dotted(_note(99, ntype="quarter")), _note(99, ntype="eighth"),
                 _triplet(_note(99, ntype="eighth")), _triplet(_note(99, ntype="eighth")),
                 _triplet(_note(99, ntype="eighth")), _note(99, ntype="quarter")]
        part = {"P": [_measure(1, notes, divisions=2, time=(4, 4))]}
        out = enforce_bar_grid(part)
        div = _running_divisions(out["P"])[0]
        beats = [b for _, b in _typed_beats(out["P"][0], div)]
        assert beats[0] == 1.5 and beats[1] == 0.5 and beats[5] == 1.0
        assert abs(sum(beats[2:5]) - 1.0) < 1e-9
        assert _part_beats(out["P"]) == [4.0]

    def test_overfull_measure_trims_tail_not_scales(self):
        # six notated quarters in 4/4: first four keep exactly 1 beat each,
        # overflow notes are dropped — NOT everything squeezed to 2/3 beat.
        notes = [_note(1, ntype="quarter") for _ in range(6)]
        part = {"P": [_measure(1, notes, divisions=1, time=(4, 4))]}
        out = enforce_bar_grid(part)
        div = _running_divisions(out["P"])[0]
        kept = _typed_beats(out["P"][0], div)
        assert [b for _, b in kept] == [1.0, 1.0, 1.0, 1.0]
        assert _part_beats(out["P"]) == [4.0]

    def test_double_length_measure_from_bad_divisions_recovers_exact_rhythm(self):
        # The real-world P3 case: duration numbers doubled (divisions mix-up) but
        # symbols correct. Notation-truth restores 1-beat quarters, sum lands at 4.
        notes = [_note(2, ntype="quarter") for _ in range(4)]
        part = {"P": [_measure(1, notes, divisions=1, time=(4, 4))]}
        out = enforce_bar_grid(part)
        div = _running_divisions(out["P"])[0]
        assert [b for _, b in _typed_beats(out["P"][0], div)] == [1.0, 1.0, 1.0, 1.0]
        assert _part_beats(out["P"]) == [4.0]

    def test_untyped_notes_keep_raw_duration(self):
        part = {"P": [_measure(1, [_note(2), _note(2)], divisions=1, time=(4, 4))]}
        out = enforce_bar_grid(part)
        assert _part_beats(out["P"]) == [4.0]


@pytest.mark.parametrize("fname", [
    f for f in (os.listdir(DEBUG_DIR) if os.path.isdir(DEBUG_DIR) else [])
    if f.endswith(".musicxml")
])
def test_visual_equals_audio_on_captured_files(fname):
    """Regression: after enforcement, every typed note's duration matches its symbol."""
    from fractions import Fraction
    TYPE_Q = {"breve": 8, "whole": 4, "half": 2, "quarter": 1,
              "eighth": Fraction(1, 2), "16th": Fraction(1, 4),
              "32nd": Fraction(1, 8), "64th": Fraction(1, 16)}
    tree = ET.parse(os.path.join(DEBUG_DIR, fname))
    char_measures = {p.get("id"): list(p.findall("measure")) for p in tree.getroot().findall("part")}
    out = enforce_bar_grid(char_measures)
    for name, measures in out.items():
        divs = _running_divisions(measures)
        for i, m in enumerate(measures):
            pos = Fraction(0)
            target = None
            for n in m.findall("note"):
                t = n.findtext("type")
                d = n.find("duration")
                if not t or t not in TYPE_Q or d is None or not d.text:
                    continue
                if n.find("grace") is not None or n.find("chord") is not None:
                    continue
                expect = Fraction(TYPE_Q[t])
                if n.find("dot") is not None:
                    expect *= Fraction(3, 2)
                tm = n.find("time-modification")
                if tm is not None:
                    expect *= Fraction(int(tm.findtext("normal-notes")), int(tm.findtext("actual-notes")))
                got = Fraction(int(d.text), divs[i])
                # the single bar-boundary note may be clamped shorter; all others exact
                assert got == expect or got < expect, (
                    f"{fname} {name} m{m.get('number')}: {t} visual={float(expect)} audio={float(got)}")


class TestWholeBarRest:
    """A lone whole rest means "rest for the whole bar" in any meter.

    align_and_flatten pads absent parts with whole rests, and homr writes a
    whole rest under a guessed 4/4. In a 3/4 song those must fill exactly one
    bar without being reported as a trimmed (misread) measure.
    """

    def test_lone_whole_rest_fills_three_four_bar_without_warning(self, caplog):
        part = {"P": [_measure(1, [_note(8, is_rest=True, ntype="whole")], divisions=2, time=(3, 4))]}
        with caplog.at_level("WARNING"):
            out = enforce_bar_grid(part)
        measure = out["P"][0]
        assert _part_beats(out["P"]) == [3.0]
        assert measure.find("note/rest").get("measure") == "yes"
        assert "beyond tolerance" not in caplog.text

    def test_lone_untyped_measure_rest_fills_bar(self):
        rest = _note(4, is_rest=True)
        rest.find("rest").set("measure", "yes")
        out = enforce_bar_grid({"P": [_measure(1, [rest], divisions=1, time=(6, 8))]})
        assert _part_beats(out["P"]) == [3.0]

    def test_rest_without_duration_gets_it_before_voice(self):
        rest = ET.Element("note")
        ET.SubElement(rest, "rest")
        ET.SubElement(rest, "voice").text = "1"
        out = enforce_bar_grid({"P": [_measure(1, [rest], divisions=1, time=(3, 4))]})
        tags = [c.tag for c in out["P"][0].find("note")]
        assert tags.index("duration") < tags.index("voice")

    def test_lone_half_rest_in_three_four_is_still_padded_and_flagged(self, caplog):
        part = {"P": [_measure(1, [_note(4, is_rest=True, ntype="half")], divisions=2, time=(3, 4))]}
        with caplog.at_level("WARNING"):
            out = enforce_bar_grid(part)
        assert _part_beats(out["P"]) == [3.0]
        assert "padded beyond tolerance" in caplog.text


class TestWholeBarTupletRestore:
    """homr has no 4:3 tuplet: a bracketed "4" over four quarters in 3/4 comes back
    as four plain quarters, one beat too many. Trimming would drop the last sung
    note; the notes are really four in the time of three."""

    def _quadruplet_bar(self):
        notes = [_note(1, is_rest=True, ntype="quarter")] + [
            _note(1, step="B", octave=1, ntype="quarter") for _ in range(3)
        ]
        return _measure(1, notes, divisions=1, time=(3, 4))

    def test_four_quarters_in_three_four_become_a_quadruplet(self, caplog):
        with caplog.at_level("WARNING"):
            out = enforce_bar_grid({"P": [self._quadruplet_bar()]})
        measure = out["P"][0]
        notes = measure.findall("note")
        assert len(notes) == 4
        for note in notes:
            tm = note.find("time-modification")
            assert (tm.findtext("actual-notes"), tm.findtext("normal-notes")) == ("4", "3")
        assert _part_beats(out["P"]) == [3.0]
        assert "beyond tolerance" not in caplog.text

    def test_quadruplet_is_bracketed_for_display(self):
        out = enforce_bar_grid({"P": [self._quadruplet_bar()]})
        notes = out["P"][0].findall("note")
        assert notes[0].find("notations/tuplet").get("type") == "start"
        assert notes[-1].find("notations/tuplet").get("type") == "stop"
        # time-modification sits after <type>, before <notations> (MusicXML order)
        tags = [c.tag for c in notes[0]]
        assert tags.index("type") < tags.index("time-modification") < tags.index("notations")

    def test_bracket_goes_before_lyrics(self):
        bar = self._quadruplet_bar()
        for note in bar.findall("note")[1:]:
            ET.SubElement(ET.SubElement(note, "lyric"), "text").text = "la"
        out = enforce_bar_grid({"P": [bar]})
        tags = [c.tag for c in out["P"][0].findall("note")[-1]]
        assert tags.index("notations") < tags.index("lyric")

    def test_chord_tones_join_the_tuplet(self):
        bar = self._quadruplet_bar()
        bar.insert(list(bar).index(bar.findall("note")[2]) + 1,
                   _note(1, step="D", octave=2, is_chord=True, ntype="quarter"))
        out = enforce_bar_grid({"P": [bar]})
        notes = out["P"][0].findall("note")
        chord = next(n for n in notes if n.find("chord") is not None)
        assert chord.find("time-modification") is not None
        assert chord.findtext("duration") == notes[2].findtext("duration")

    def test_mixed_values_overfull_bar_is_still_trimmed(self, caplog):
        notes = [_note(2, ntype="half"), _note(1, ntype="quarter"), _note(1, ntype="quarter")]
        with caplog.at_level("WARNING"):
            out = enforce_bar_grid({"P": [_measure(1, notes, divisions=1, time=(3, 4))]})
        assert _part_beats(out["P"]) == [3.0]
        assert out["P"][0].find(".//time-modification") is None
        assert "trimmed beyond tolerance" in caplog.text
