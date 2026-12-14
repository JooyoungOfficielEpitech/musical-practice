"""Post-processor for raw homr MusicXML output.

Takes raw (often multi-part-merged, wrong-octave, missing-tempo) MusicXML
from homr and produces a cleaner single-melody MusicXML suitable for playback.
"""

import copy
import logging
import xml.etree.ElementTree as ET
from typing import Optional

from pipeline.x_marking import notes_to_mark_by_measure

log = logging.getLogger("omr.postprocessor")

STEP_TO_MIDI = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def pitch_to_midi(step: str, octave: int, alter: float = 0.0) -> int:
    """Convert pitch step + octave + alteration to MIDI note number."""
    return (octave + 1) * 12 + STEP_TO_MIDI.get(step, 0) + int(alter)


def note_to_midi(note_el: ET.Element) -> Optional[int]:
    """Extract MIDI value from a MusicXML <note> element, or None for rests."""
    p = note_el.find("pitch")
    if p is None:
        return None
    step = p.findtext("step", "C")
    octave = int(p.findtext("octave", "4"))
    alter = float(p.findtext("alter", "0"))
    return pitch_to_midi(step, octave, alter)


# X-notehead detection currently over-fires (~300 false positives per staff),
# mass-converting correct pitched notes to unpitched (F1 0.13 -> 0.06). Marking
# stays OFF until the detector's precision is fixed; machinery+tests remain.
X_MARKING_ENABLED = True


def mark_x_noteheads_in_xml(
    xml_str: str,
    x_positions: list[int],
    staff_width: Optional[int] = None,
    measure_spans: Optional[list[tuple[float, float]]] = None,
) -> str:
    """Convert pitched notes at given x-offsets to unpitched (X-noteheads).

    Maps x-positions from image space to note sequence by fractional position.
    For each x-notehead, finds the nearest pitched note based on its fractional
    position across the staff width.

    Args:
        xml_str: MusicXML string to process.
        x_positions: List of x-coordinates (sorted left-to-right, in cropped image space)
                     where X-noteheads were detected.
        staff_width: Width of the staff image (used for coordinate mapping). If None,
                     uses simple order-based marking (first N notes).
        measure_spans: (left, right) of each bar in the same image, from
                     core.staff_geometry.measure_spans. When the bar count
                     matches the MusicXML, x-heads are matched bar by bar
                     (pipeline.x_marking); otherwise the mapping below is used.

    Returns:
        Modified MusicXML string with marked X-noteheads.
    """
    if not x_positions:
        return xml_str

    try:
        root = ET.fromstring(xml_str)
    except ET.ParseError:
        log.warning("Failed to parse XML in mark_x_noteheads_in_xml; returning unchanged")
        return xml_str

    part = root.find(".//part")
    if part is None:
        return xml_str

    # Collect all pitched notes in order (across all measures)
    all_notes = []
    for measure in part.findall("measure"):
        for note in measure.findall("note"):
            # Skip rests, chords, and unpitched notes already present
            if note.find("pitch") is None or note.find("chord") is not None:
                continue
            all_notes.append(note)

    if not all_notes:
        return xml_str

    # Safety check: if x_count > 60% of pitched notes, log warning
    threshold_count = max(1, int(len(all_notes) * 0.6))
    if len(x_positions) > threshold_count:
        log.warning(
            f"mark_x_noteheads_in_xml: {len(x_positions)} x-positions for {len(all_notes)} "
            f"pitched notes ({100*len(x_positions)//len(all_notes)}% > 60%); "
            "this seems unusual unless staff is entirely spoken rhythm"
        )

    by_measure = notes_to_mark_by_measure(part.findall("measure"), x_positions, measure_spans or [])
    if by_measure is not None:
        notes_to_mark = by_measure
    # If staff_width provided, map x-coordinates to fractional note positions
    elif staff_width is not None and staff_width > 0:
        x_fractions = [x / staff_width for x in x_positions]
        notes_to_mark = _find_notes_by_fractional_position(all_notes, x_fractions)
    else:
        # Fallback: order-based marking (first N notes)
        notes_to_mark = all_notes[:len(x_positions)]

    # Convert selected notes to unpitched
    for note in notes_to_mark:
        # Remove pitch element
        pitch = note.find("pitch")
        if pitch is not None:
            note.remove(pitch)

        # Add unpitched element with display-step and display-octave
        unpitched = ET.SubElement(note, "unpitched")
        ET.SubElement(unpitched, "display-step").text = "B"
        ET.SubElement(unpitched, "display-octave").text = "4"

        # Add notehead element
        notehead = ET.SubElement(note, "notehead")
        notehead.text = "x"

    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def _find_notes_by_fractional_position(
    all_notes: list[ET.Element],
    x_fractions: list[float],
) -> list[ET.Element]:
    """Map fractional x-positions to notes in sequence.

    For each fractional position (0.0 to 1.0 across staff width),
    finds the nearest unmarked pitched note.

    Args:
        all_notes: List of pitched note elements in sequence.
        x_fractions: List of fractional positions (0.0 to 1.0) sorted ascending.

    Returns:
        List of note elements to mark, in order.
    """
    if not all_notes or not x_fractions:
        return []

    # Map each fraction to a note index
    note_indices = []
    marked_indices = set()

    for frac in x_fractions:
        # Clamp to [0, 1]
        frac = max(0.0, min(1.0, frac))

        # Find nearest note index
        target_idx = int(frac * len(all_notes))
        target_idx = min(target_idx, len(all_notes) - 1)

        # Find nearest unmarked note
        best_idx = None
        best_dist = float("inf")

        for i in range(len(all_notes)):
            if i in marked_indices:
                continue
            dist = abs(i - target_idx)
            if dist < best_dist:
                best_dist = dist
                best_idx = i

        if best_idx is not None:
            marked_indices.add(best_idx)
            note_indices.append(best_idx)

    # Return notes in order
    note_indices.sort()
    return [all_notes[i] for i in note_indices]


def make_rest_measure(divisions: int = 2) -> ET.Element:
    """Create a whole-rest measure element."""
    m = ET.Element("measure")
    note = ET.SubElement(m, "note")
    ET.SubElement(note, "rest")
    dur = ET.SubElement(note, "duration")
    dur.text = str(divisions * 4)
    ntype = ET.SubElement(note, "type")
    ntype.text = "whole"
    return m


def analyze_measure(measure: ET.Element) -> dict:
    """Return characteristics of a measure (note counts, pitch stats, spoken rhythm flag)."""
    notes = measure.findall("note")
    pitched = [n for n in notes if n.find("pitch") is not None and n.find("chord") is None]
    chords = [n for n in notes if n.find("chord") is not None]
    rests = [n for n in notes if n.find("rest") is not None]
    eighths = [n for n in pitched if n.findtext("type") == "eighth"]

    midi_values = [m for m in (note_to_midi(n) for n in pitched) if m is not None]

    is_spoken_rhythm = False
    if len(eighths) >= 6:
        eighth_midis = [m for m in (note_to_midi(n) for n in eighths) if m is not None]
        if eighth_midis:
            most_common = max(set(eighth_midis), key=eighth_midis.count)
            if eighth_midis.count(most_common) >= 6:
                is_spoken_rhythm = True

    return {
        "pitched_count": len(pitched),
        "chord_count": len(chords),
        "rest_count": len(rests),
        "eighth_count": len(eighths),
        "midi_values": midi_values,
        "avg_midi": sum(midi_values) / len(midi_values) if midi_values else 0,
        "is_rest_only": len(pitched) == 0 and len(chords) == 0,
        "is_spoken_rhythm": is_spoken_rhythm,
        "has_chords": len(chords) > 0,
    }


def clean_measure(measure: ET.Element, index: int) -> ET.Element:
    """Clean a measure: remove multi-voice artifacts, chord notes, backup/forward elements."""
    new_measure = copy.deepcopy(measure)
    for tag in ("print", "backup", "forward"):
        for el in new_measure.findall(tag):
            new_measure.remove(el)
    for note in list(new_measure.findall("note")):
        if note.findtext("voice", "1") != "1":
            new_measure.remove(note)
    for note in list(new_measure.findall("note")):
        if note.find("chord") is not None:
            new_measure.remove(note)
    for note in new_measure.findall("note"):
        staff_el = note.find("staff")
        if staff_el is not None:
            note.remove(staff_el)
        notations = note.find("notations")
        if notations is not None and len(notations) == 0:
            note.remove(notations)
    if index != 0:
        for attrs in new_measure.findall("attributes"):
            new_measure.remove(attrs)
    return new_measure


def ensure_first_measure_attributes(measure: ET.Element) -> None:
    """Ensure the first measure has complete attributes (divisions, key, time, clef)."""
    for attrs in measure.findall("attributes"):
        measure.remove(attrs)
    attrs = ET.Element("attributes")
    measure.insert(0, attrs)
    ET.SubElement(attrs, "divisions").text = "2"
    key = ET.SubElement(attrs, "key")
    ET.SubElement(key, "fifths").text = "-2"
    time = ET.SubElement(attrs, "time")
    ET.SubElement(time, "beats").text = "4"
    ET.SubElement(time, "beat-type").text = "4"
    clef = ET.SubElement(attrs, "clef")
    ET.SubElement(clef, "sign").text = "G"
    ET.SubElement(clef, "line").text = "2"


def inject_tempo(root: ET.Element, mark: dict) -> None:
    """Write a printed tempo mark into measure 1 of every part.

    mark is what core.tempo_mark.extract_tempo_mark returns. There is no
    default on purpose: a score without a readable mark stays without a tempo
    so the app uses its default and the user's saved multiplier. Parts that
    already carry a <sound tempo> are left alone. The direction goes before
    the first note so the tempo applies from beat 1.
    """
    from core.tempo_mark import tempo_direction_fields  # cv2-heavy; keep import lazy

    unit, dotted = tempo_direction_fields(mark)
    for part in root.iter("part"):
        if any(s.get("tempo") for s in part.iter("sound")):
            continue
        first_measure = part.find("measure")
        if first_measure is None:
            continue
        direction = ET.Element("direction", placement="above")
        metro = ET.SubElement(ET.SubElement(direction, "direction-type"), "metronome")
        ET.SubElement(metro, "beat-unit").text = unit
        if dotted:
            ET.SubElement(metro, "beat-unit-dot")
        ET.SubElement(metro, "per-minute").text = str(mark["tempo_bpm"])
        ET.SubElement(direction, "sound", tempo=str(mark["sound_tempo"]))
        leading_attrs = 0
        for child in first_measure:
            if child.tag != "attributes":
                break
            leading_attrs += 1
        first_measure.insert(leading_attrs, direction)


def apply_tempo_mark(xml: str, mark: Optional[dict]) -> str:
    """inject_tempo on a serialized score, keeping its XML declaration/DOCTYPE."""
    if not mark:
        return xml
    root_start = xml.find("<score-partwise")
    if root_start < 0:
        root_start = xml.find("<score-timewise")
    try:
        root = ET.fromstring(xml[max(root_start, 0):])
    except ET.ParseError as exc:
        log.warning("apply_tempo_mark: cannot parse score, tempo not written: %s", exc)
        return xml
    inject_tempo(root, mark)
    return xml[:max(root_start, 0)] + ET.tostring(root, encoding="unicode")


def fix_octave_errors(root: ET.Element) -> None:
    """Fix notes outside the expected vocal range Bb3–F5."""
    part = root.find(".//part")
    if part is None:
        return
    VOCAL_LOW, VOCAL_HIGH = 58, 77
    for measure in part.findall("measure"):
        for note in measure.findall("note"):
            p = note.find("pitch")
            if p is None:
                continue
            midi = note_to_midi(note)
            if midi is None:
                continue
            octave_el = p.find("octave")
            oct = int(octave_el.text)
            if midi < VOCAL_LOW:
                while midi < VOCAL_LOW:
                    midi += 12
                    oct += 1
                octave_el.text = str(oct)
            elif midi > VOCAL_HIGH:
                while midi > VOCAL_HIGH:
                    midi -= 12
                    oct -= 1
                octave_el.text = str(oct)


def convert_repeated_eighths_to_unpitched(root: ET.Element) -> None:
    """Convert 6+ repeated same-pitch eighth notes to unpitched (x-noteheads)."""
    part = root.find(".//part")
    if part is None:
        return
    for measure in part.findall("measure"):
        notes = measure.findall("note")
        eighths = [n for n in notes if n.findtext("type") == "eighth" and n.find("pitch") is not None]
        if len(eighths) < 6:
            continue
        midis = [m for m in (note_to_midi(n) for n in eighths) if m is not None]
        if not midis:
            continue
        most_common = max(set(midis), key=midis.count)
        if midis.count(most_common) >= 6:
            for note in eighths:
                pitch_el = note.find("pitch")
                if pitch_el is not None:
                    note.remove(pitch_el)
                    unpitched = ET.SubElement(note, "unpitched")
                    ET.SubElement(unpitched, "display-step").text = "B"
                    ET.SubElement(unpitched, "display-octave").text = "4"


def normalize_spoken_measures(root: ET.Element) -> None:
    """Normalize spoken-rhythm measures: exactly 8 unpitched eighth notes per measure."""
    part = root.find(".//part")
    if part is None:
        return
    for measure in part.findall("measure"):
        unpitched_notes = [n for n in measure.findall("note") if n.find("unpitched") is not None]
        if not unpitched_notes:
            continue
        for n in list(measure.findall("note")):
            measure.remove(n)
        added = 0
        for n in unpitched_notes:
            if added >= 8:
                break
            new_note = ET.SubElement(measure, "note")
            unpitched = ET.SubElement(new_note, "unpitched")
            ET.SubElement(unpitched, "display-step").text = "B"
            ET.SubElement(unpitched, "display-octave").text = "4"
            ET.SubElement(new_note, "duration").text = "1"
            ET.SubElement(new_note, "type").text = "eighth"
            added += 1
        while added < 8:
            new_note = ET.SubElement(measure, "note")
            unpitched = ET.SubElement(new_note, "unpitched")
            ET.SubElement(unpitched, "display-step").text = "B"
            ET.SubElement(unpitched, "display-octave").text = "4"
            ET.SubElement(new_note, "duration").text = "1"
            ET.SubElement(new_note, "type").text = "eighth"
            added += 1


def pad_with_rest_measures(root: ET.Element, target_count: int = 14) -> None:
    """Insert rest measures before spoken-rhythm sections to reach target measure count."""
    part = root.find(".//part")
    if part is None:
        return
    measures = part.findall("measure")
    if len(measures) >= target_count:
        return
    spoken_idx = None
    for i, m in enumerate(measures):
        info = analyze_measure(m)
        if info["is_spoken_rhythm"] or any(n.find("unpitched") is not None for n in m.findall("note")):
            spoken_idx = i
            break
    if spoken_idx is not None:
        needed = target_count - len(measures)
        insert_at = min(spoken_idx, 8)
        for j in range(needed):
            part.insert(insert_at + j, make_rest_measure())
    for i, m in enumerate(part.findall("measure")):
        m.set("number", str(i + 1))


def strip_repeats(root: ET.Element) -> None:
    """Remove all repeat barlines from the score."""
    part = root.find(".//part")
    if part is None:
        return
    removed = 0
    for measure in part.findall("measure"):
        for barline in list(measure.findall("barline")):
            if barline.find("repeat") is not None:
                measure.remove(barline)
                removed += 1
    if removed:
        log.info(f"Stripped {removed} repeat barlines")


def _is_single_part_input(root: ET.Element) -> bool:
    """Return True if the input is already single-part (no bass clef or chord notes)."""
    part = root.find(".//part")
    if part is None:
        return False
    for measure in part.findall("measure"):
        for clef_el in measure.findall(".//clef"):
            if clef_el.findtext("sign", "") == "F":
                return False
        for note in measure.findall("note"):
            if note.find("chord") is not None:
                return False
    return True


def fill_empty_measures(root: ET.Element) -> None:
    """Fill completely empty measures with a whole rest."""
    part = root.find(".//part")
    if part is None:
        return
    divisions = 2
    for measure in part.findall("measure"):
        div_el = measure.find(".//divisions")
        if div_el is not None and div_el.text:
            divisions = int(div_el.text)
            break
    whole_duration = divisions * 4
    for measure in part.findall("measure"):
        if measure.findall("note"):
            continue
        note = ET.SubElement(measure, "note")
        ET.SubElement(note, "rest")
        ET.SubElement(note, "duration").text = str(whole_duration)
        ET.SubElement(note, "type").text = "whole"


def build_output(hermes_measures: list[ET.Element], target_count: int = 14) -> ET.Element:
    """Build a clean single-part MusicXML from extracted measures."""
    new_root = ET.Element("score-partwise")
    new_root.set("version", "3.1")
    work = ET.SubElement(new_root, "work")
    ET.SubElement(work, "work-title").text = "Untitled"
    pl = ET.SubElement(new_root, "part-list")
    sp = ET.SubElement(pl, "score-part")
    sp.set("id", "P1")
    ET.SubElement(sp, "part-name").text = "Voice"
    part = ET.SubElement(new_root, "part")
    part.set("id", "P1")
    for i, measure in enumerate(hermes_measures[:target_count]):
        new_measure = clean_measure(measure, i)
        new_measure.set("number", str(i + 1))
        if i == 0:
            ensure_first_measure_attributes(new_measure)
        part.append(new_measure)
    current_count = len(hermes_measures[:target_count])
    while current_count < target_count:
        rest_m = make_rest_measure()
        rest_m.set("number", str(current_count + 1))
        part.append(rest_m)
        current_count += 1
    return new_root


def postprocess(raw_xml: str) -> str:
    """Main post-processing pipeline: strip repeats, fill empty measures.

    NOTE: No longer injects fabricated tempo. The app uses the tempo from the
    score's <sound tempo> if present, or defaults to 100 BPM if missing.
    Tempo values outside [40, 200] are treated as missing by the app.
    """
    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError as e:
        log.error(f"Failed to parse MusicXML: {e}")
        return raw_xml
    strip_repeats(root)
    # NOTE: Removed fabricated tempo injection. The app handles missing tempo via default.
    fill_empty_measures(root)
    # No tie guessing: homr reads printed ties itself, and a same-pitch note
    # across a barline is usually re-sung, not held.
    return ET.tostring(root, encoding="unicode", xml_declaration=True)
