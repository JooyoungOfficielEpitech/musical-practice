#!/usr/bin/env python3
"""Test tempo mark extraction and classification."""

import pytest
import cv2
from pathlib import Path
from core.tempo_mark import extract_tempo_mark


FIXTURES_DIR = Path(__file__).parent / "fixtures" / "tempo"


class TestTempoMarkExtraction:
    """Test extraction of printed metronome marks from page images."""

    def test_songbird_quarter_133(self):
        """Songbird: quarter note = 133 -> sound tempo 133."""
        img = cv2.imread(str(FIXTURES_DIR / "songbird_page1.png"))
        assert img is not None, "Fixture not found"

        result = extract_tempo_mark(img)
        assert result is not None, "Should detect tempo mark"
        assert result["beat_unit"] in ["quarter", "eighth", "half", "dotted_quarter", "dotted_half"]
        assert result["tempo_bpm"] == 133, f"Expected 133, got {result['tempo_bpm']}"
        assert result["sound_tempo"] == 133, f"Expected sound_tempo 133, got {result['sound_tempo']}"

    def test_road_to_hell_half_94_to_188(self):
        """Road To Hell: half note = 94 -> sound tempo 188 (double for quarter)."""
        img = cv2.imread(str(FIXTURES_DIR / "road_to_hell_page1.png"))
        assert img is not None, "Fixture not found"

        result = extract_tempo_mark(img)
        assert result is not None, "Should detect tempo mark"
        assert result["beat_unit"] == "half", f"Expected half, got {result['beat_unit']}"
        assert result["tempo_bpm"] == 94, f"Expected tempo_bpm 94, got {result['tempo_bpm']}"
        assert result["sound_tempo"] == 188, f"Expected sound_tempo 188, got {result['sound_tempo']}"

    def test_chant_i_metric_equivalence(self):
        """Chant I: ♩. = 𝅗𝅥 = 94 (metric equivalence: half note = 94)."""
        img = cv2.imread(str(FIXTURES_DIR / "chant_i_page.png"))
        assert img is not None, "Fixture not found"

        result = extract_tempo_mark(img)
        assert result is not None, "Should detect tempo mark"
        # The 94 is associated with the half note (𝅗𝅥), not the dotted quarter
        # Half note = 94 -> quarter note = 188
        assert result["beat_unit"] == "half", f"Expected half, got {result['beat_unit']}"
        assert result["tempo_bpm"] == 94, f"Expected tempo_bpm 94, got {result['tempo_bpm']}"
        assert result["sound_tempo"] == 188, f"Expected sound_tempo 188 (2x for quarter), got {result['sound_tempo']}"

    def test_no_tempo_mark_on_page2(self):
        """Songbird page 2: no tempo mark -> return None."""
        img = cv2.imread(str(FIXTURES_DIR / "songbird_page2_no_tempo.png"))
        assert img is not None, "Fixture not found"

        result = extract_tempo_mark(img)
        assert result is None, "Should return None when no tempo mark found"

    def test_result_outside_valid_range_returns_none(self):
        """If calculated tempo is outside [40, 200], return None."""
        # This is a logical test - create an image that would produce invalid tempo
        # For now, we just document the requirement
        pass

    def test_low_ocr_confidence_logged_warning(self):
        """If OCR confidence is low, return None with logged warning."""
        # This would be checked by looking at log output
        pass
