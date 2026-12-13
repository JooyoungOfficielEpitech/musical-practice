"""Tests for pipeline.part_names — one part per character, however the label is spelled."""

from pipeline.part_names import canonical_names, merge_character_systems


class TestCanonicalNames:
    def test_abbreviation_and_full_name_are_one_character(self):
        # Scores print "Hades" on the first system and "Had." afterwards.
        mapping = canonical_names({"Hades": 1, "Had.": 12})
        assert mapping == {"Hades": "Had.", "Had.": "Had."}

    def test_truncated_ocr_of_the_full_name_joins_too(self):
        mapping = canonical_names({"Pers.": 9, "Persepho": 1, "Perseph": 1})
        assert set(mapping.values()) == {"Pers."}

    def test_numbered_workers_stay_apart(self):
        mapping = canonical_names({"W.1": 5, "W.2": 5, "Worker 1": 1, "Workers": 2})
        assert mapping["Worker 1"] == "W.1"
        assert mapping["W.2"] == "W.2"
        assert mapping["Workers"] == "Workers"

    def test_ambiguous_abbreviation_is_left_alone(self):
        mapping = canonical_names({"Mar.": 3, "Marius": 4, "Marguerite": 2})
        assert mapping == {"Mar.": "Mar.", "Marius": "Marius", "Marguerite": "Marguerite"}

    def test_unrelated_and_short_names_are_untouched(self):
        names = {"Eur.": 4, "Voice": 2, "Co.SA": 3, "Co.TB": 3, "Alto": 1}
        assert canonical_names(names) == {n: n for n in names}

    def test_tie_on_count_prefers_the_longer_name(self):
        assert canonical_names({"Orph.": 2, "Orpheus": 2})["Orph."] == "Orpheus"


class TestMergeCharacterSystems:
    def test_systems_from_both_spellings_land_in_one_part(self):
        merged = merge_character_systems({
            "Hades": {0: ["m1"]},
            "Had.": {1: ["m2"], 2: ["m3"]},
            "Eur.": {0: ["e1"]},
        })
        assert merged == {"Had.": {0: ["m1"], 1: ["m2"], 2: ["m3"]}, "Eur.": {0: ["e1"]}}

    def test_same_system_under_both_spellings_keeps_the_canonical_one(self):
        merged = merge_character_systems({"Hades": {0: ["full"]}, "Had.": {0: ["abbr"], 1: ["x"]}})
        assert merged == {"Had.": {0: ["abbr"], 1: ["x"]}}

    def test_input_is_not_mutated(self):
        src = {"Hades": {0: ["m1"]}, "Had.": {1: ["m2"]}}
        merge_character_systems(src)
        assert src == {"Hades": {0: ["m1"]}, "Had.": {1: ["m2"]}}
