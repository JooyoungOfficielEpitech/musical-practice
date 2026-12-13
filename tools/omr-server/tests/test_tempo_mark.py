"""Tests for core.tempo_mark: printed metronome mark → MusicXML tempo.

Fixtures are the top 40% of real score pages at the resolution the pipeline
renders (Hadestown vocal score), plus one synthetic mark: the "♩." from the
Chant I header spliced in front of its "= 94", since no page in the book has a
dotted-quarter tempo mark.
"""

from pathlib import Path

import cv2
import pytest

import core.tempo_mark as tempo_mark
from core.tempo_mark import extract_tempo_mark, tempo_direction_fields

FIXTURES = Path(__file__).parent / "fixtures" / "tempo"


def _load(name):
    img = cv2.imread(str(FIXTURES / name))
    assert img is not None, f"missing fixture {name}"
    return img


@pytest.mark.parametrize(
    "fixture, beat_unit, tempo_bpm, sound_tempo",
    [
        ("songbird_page1.png", "quarter", 133, 133),            # (♩ = 133)
        ("road_to_hell_page1.png", "half", 94, 188),            # 𝅗𝅥 = 94
        ("chant_i_page.png", "half", 94, 188),                  # ♩. = 𝅗𝅥 = 94: number belongs to 𝅗𝅥
        ("synthetic_dotted_quarter_94.png", "dotted_quarter", 94, 141),
    ],
)
def test_reads_mark_and_beat_unit(fixture, beat_unit, tempo_bpm, sound_tempo):
    assert extract_tempo_mark(_load(fixture)) == {
        "beat_unit": beat_unit,
        "tempo_bpm": tempo_bpm,
        "sound_tempo": sound_tempo,
    }


def test_page_without_mark_returns_none():
    assert extract_tempo_mark(_load("songbird_page2_no_tempo.png")) is None


def test_symbol_touching_the_stem_returns_none():
    """An arrow drawn onto the stem of "♩ = 92" could pass for a flag: don't guess."""
    assert extract_tempo_mark(_load("arrow_on_stem_92.png")) is None


def test_unreadable_glyph_never_falls_back_to_a_guess(monkeypatch):
    """The number alone must not decide the unit (94 could be ♩ or 𝅗𝅥)."""
    monkeypatch.setattr(tempo_mark, "_notehead_kind", lambda *a, **k: None)
    assert extract_tempo_mark(_load("road_to_hell_page1.png")) is None


def test_result_outside_app_range_returns_none(monkeypatch):
    """𝅗𝅥 = 120 means 240 quarter BPM, which the app would reject anyway."""
    box = tempo_mark._Box(0, 0, 10, 10)
    monkeypatch.setattr(tempo_mark, "_find_tempo_text", lambda img: (box, 120))
    monkeypatch.setattr(tempo_mark, "classify_beat_unit", lambda gray, b: "half")
    assert extract_tempo_mark(_load("road_to_hell_page1.png")) is None


def test_low_confidence_ocr_is_ignored(monkeypatch):
    class FakeResult:
        boxes = [[[0, 0], [50, 0], [50, 20], [0, 20]]]
        txts = ["= 133"]
        scores = [tempo_mark.MIN_OCR_CONFIDENCE - 0.01]

    monkeypatch.setattr(tempo_mark, "_get_ocr", lambda: (lambda img: FakeResult()))
    assert extract_tempo_mark(_load("songbird_page1.png")) is None


@pytest.mark.parametrize(
    "beat_unit, expected",
    [
        ("quarter", ("quarter", False)),
        ("dotted_quarter", ("quarter", True)),
        ("half", ("half", False)),
        ("dotted_half", ("half", True)),
    ],
)
def test_musicxml_beat_unit_fields(beat_unit, expected):
    assert tempo_direction_fields({"beat_unit": beat_unit}) == expected
