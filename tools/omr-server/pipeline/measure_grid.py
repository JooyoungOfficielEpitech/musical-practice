"""Force every measure of every part onto a shared bar grid.

The mobile-app MusicXML parser (client/lib/audio/musicXmlParser.ts) schedules each
<part> independently, accumulating note durations from t=0, and never re-synchronises
parts at barlines. So if any measure of one part sums to a different number of beats
than the same measure in another part, those parts drift apart for the rest of the
piece — this is the "Hermes 음이랑 앙상블 음이 어긋난다" bug.

align_and_flatten already equalises measure COUNT across parts per system. This module
adds the missing guarantee: every measure sums to EXACTLY bar_beats. Once that holds,
every part has the same cumulative beats at every barline, so cross-part drift is
mathematically impossible regardless of any per-part OMR rhythm error.

Runs AFTER normalize_divisions, in two stages per measure:

1. NOTATION-TRUTH REBUILD: every note that carries a <type> gets its <duration>
   recomputed from the notated symbol (type × dots × time-modification). OMR reads
   symbols — its raw duration numbers are the least reliable field (divisions
   mix-ups produced measures summing to 2/3 or 2× of a bar). After this stage,
   what the user SEES on the score is exactly what PLAYS. Durations are never
   scale-compressed: that produced un-notatable lengths (0.417 beats) that made
   one part's rhythm drift inside the bar against the others.

2. BAR FIT: short measures are padded with a trailing rest; over-full measures are
   trimmed from the tail (the bar-boundary note is clamped, later notes dropped).
   Splitting is deliberately avoided: it would change the measure count and
   re-break cross-part alignment.
"""
from __future__ import annotations
import copy
import logging
import math
import xml.etree.ElementTree as ET
from fractions import Fraction

log = logging.getLogger("omr.measure_grid")

DEFAULT_DIVISIONS = 2
DEFAULT_BAR_BEATS = 4.0  # 4/4
# Fine work grid: 96 per quarter keeps 64ths (6), dotted values and triplets exact.
MIN_WORK_DIVISIONS = 96

# Quarter-note beats per notated type.
TYPE_QUARTERS: dict[str, Fraction] = {
    "breve": Fraction(8),
    "whole": Fraction(4),
    "half": Fraction(2),
    "quarter": Fraction(1),
    "eighth": Fraction(1, 2),
    "16th": Fraction(1, 4),
    "32nd": Fraction(1, 8),
    "64th": Fraction(1, 16),
}

_TIMED_TAGS = ("note", "backup", "forward")


def _part_divisions(measures: list[ET.Element]) -> int:
    """First <divisions> declared anywhere in the part (sticky), or the default."""
    for m in measures:
        d = m.find(".//divisions")
        if d is not None and d.text:
            return int(d.text)
    return DEFAULT_DIVISIONS


def _running_bar_beats(measures: list[ET.Element], override: float | None) -> list[float]:
    """Quarter-note beats per bar for each measure (sticky from <time>, or override)."""
    if override is not None:
        return [override] * len(measures)
    current = DEFAULT_BAR_BEATS
    out: list[float] = []
    for m in measures:
        t = m.find(".//time")
        if t is not None:
            beats = t.findtext("beats")
            beat_type = t.findtext("beat-type")
            if beats and beat_type and int(beat_type) > 0:
                current = int(beats) * 4 / int(beat_type)
        out.append(current)
    return out


def _span(measure: ET.Element) -> int:
    """Total occupied duration of a measure's main voice (chord notes share a slot)."""
    total = 0
    for note in measure.findall("note"):
        if note.find("chord") is not None:
            continue
        d = note.find("duration")
        if d is not None and d.text:
            total += int(d.text)
    for tag in ("backup", "forward"):
        for el in measure.findall(tag):
            d = el.find("duration")
            if d is not None and d.text:
                total += int(d.text)
    return total


def _scale_all_durations(measure: ET.Element, factor: int) -> None:
    """Multiply every timed <duration> by an integer factor (exact; type stays valid)."""
    if factor == 1:
        return
    for tag in _TIMED_TAGS:
        for el in measure.findall(tag):
            d = el.find("duration")
            if d is not None and d.text:
                d.text = str(int(d.text) * factor)


def _append_rest(measure: ET.Element, duration: int) -> None:
    """Append a single trailing rest of the given duration (no <type>: it may be irregular)."""
    note = ET.SubElement(measure, "note")
    ET.SubElement(note, "rest")
    ET.SubElement(note, "duration").text = str(duration)


def _notation_beats(note: ET.Element) -> Fraction | None:
    """Quarter-note beats implied by the notated symbol, or None if untyped."""
    ntype = note.findtext("type")
    if ntype not in TYPE_QUARTERS:
        return None
    beats = TYPE_QUARTERS[ntype]
    dots = len(note.findall("dot"))
    if dots:
        # 1 dot → 3/2, 2 dots → 7/4, n dots → 2 - 2^-n
        beats *= Fraction(2) - Fraction(1, 2 ** dots)
    tm = note.find("time-modification")
    if tm is not None:
        actual = tm.findtext("actual-notes")
        normal = tm.findtext("normal-notes")
        if actual and normal and int(actual) > 0:
            beats *= Fraction(int(normal), int(actual))
    return beats


def _rebuild_durations(measure: ET.Element, work_div: int) -> None:
    """Set every typed note's <duration> to its notated value (visual == audio)."""
    for note in measure.findall("note"):
        if note.find("grace") is not None:
            continue
        beats = _notation_beats(note)
        if beats is None:
            continue  # untyped (whole-measure rests, padding) keep raw duration
        val = beats * work_div
        d = note.find("duration")
        if d is None:
            d = ET.SubElement(note, "duration")
        d.text = str(max(1, round(val)))


# <note> children that come before <time-modification> (MusicXML order).
_BEFORE_TIME_MODIFICATION = ("chord", "pitch", "rest", "unpitched", "duration", "tie",
                             "instrument", "voice", "type", "dot", "accidental")


def _set_time_modification(note: ET.Element, actual: int, normal: int) -> None:
    tm = ET.Element("time-modification")
    ET.SubElement(tm, "actual-notes").text = str(actual)
    ET.SubElement(tm, "normal-notes").text = str(normal)
    pos = 0
    for i, child in enumerate(note):
        if child.tag in _BEFORE_TIME_MODIFICATION:
            pos = i + 1
    note.insert(pos, tm)


def _mark_tuplet(note: ET.Element, kind: str) -> None:
    notations = note.find("notations")
    if notations is None:
        notations = ET.Element("notations")
        lyric = note.find("lyric")  # <notations> precedes <lyric> in MusicXML
        note.insert(list(note).index(lyric) if lyric is not None else len(note), notations)
    ET.SubElement(notations, "tuplet", {"type": kind, "bracket": "yes", "show-number": "actual"})


def _restore_whole_bar_tuplet(measure: ET.Element, bar_beats: Fraction, work_div: int) -> bool:
    """Turn k equal notes that overfill the bar by one into "k in the time of k-1".

    homr has no 4:3 tuplet, so a bracketed "4" over four quarters in 3/4 is read
    as four plain quarters. Only fires when every note in the bar has the same
    notated value, exactly k-1 of them fill the bar, and the tuplet value is
    exact on the work grid (otherwise visual and audio durations would differ).
    """
    notes = [n for n in measure.findall("note") if n.find("chord") is None and n.find("grace") is None]
    if len(notes) < 3 or any(n.find("time-modification") is not None for n in notes):
        return False
    values = {(n.findtext("type"), len(n.findall("dot"))) for n in notes}
    unit = _notation_beats(notes[0])
    if len(values) != 1 or unit is None or unit * (len(notes) - 1) != bar_beats:
        return False
    if (bar_beats / len(notes) * work_div).denominator != 1:
        return False
    for note in measure.findall("note"):
        if note.find("grace") is None:  # chord tones share their base note's value
            _set_time_modification(note, len(notes), len(notes) - 1)
    _mark_tuplet(notes[0], "start")
    _mark_tuplet(notes[-1], "stop")
    return True


def _whole_bar_rest(measure: ET.Element) -> ET.Element | None:
    """The measure's only note when it is a whole-measure rest, else None.

    A lone whole rest (or <rest measure="yes"/>, or an untyped lone rest) means
    "rest for the entire bar" in any meter, e.g. alignment padding in 3/4.
    """
    notes = [n for n in measure.findall("note") if n.find("chord") is None and n.find("grace") is None]
    if len(notes) != 1 or notes[0].find("rest") is None:
        return None
    rest = notes[0]
    if rest.find("rest").get("measure") == "yes" or rest.findtext("type") in (None, "whole"):
        return rest
    return None


def _fill_bar_with_rest(rest: ET.Element, target: int) -> None:
    rest.find("rest").set("measure", "yes")
    d = rest.find("duration")
    if d is None:
        d = ET.Element("duration")
        rest.insert(list(rest).index(rest.find("rest")) + 1, d)  # before <voice>/<type>
    d.text = str(target)


def _trim_to(measure: ET.Element, target: int) -> None:
    """Trim the measure tail so the main voice sums to exactly `target`.

    The bar-boundary note is clamped to the remaining space; notes fully past the
    bar are removed (chord notes follow their base note's fate). Earlier notes
    keep their notated durations untouched.
    """
    pos = 0
    base_removed = False
    base_dur = 0
    to_remove: list[ET.Element] = []
    for note in measure.findall("note"):
        d = note.find("duration")
        if d is None or not d.text:
            continue
        if note.find("chord") is not None:
            if base_removed:
                to_remove.append(note)
            else:
                d.text = str(base_dur)
            continue
        dur = int(d.text)
        if pos >= target:
            base_removed = True
            to_remove.append(note)
        elif pos + dur > target:
            base_dur = target - pos
            base_removed = False
            d.text = str(base_dur)
            pos = target
        else:
            base_dur = dur
            base_removed = False
            pos += dur
    for note in to_remove:
        measure.remove(note)


def _strip_divisions(measure: ET.Element) -> None:
    for attrs in measure.findall("attributes"):
        for d in attrs.findall("divisions"):
            attrs.remove(d)
        if len(attrs) == 0:
            measure.remove(attrs)


def _set_divisions(measure: ET.Element, value: int) -> None:
    """Declare <divisions>=value as the first entry of the measure's <attributes>."""
    attrs = measure.find("attributes")
    if attrs is None:
        attrs = ET.Element("attributes")
        measure.insert(0, attrs)
    existing = attrs.find("divisions")
    if existing is None:
        existing = ET.Element("divisions")
        attrs.insert(0, existing)
    existing.text = str(value)


def enforce_bar_grid(
    char_measures: dict[str, list[ET.Element]],
    bar_beats: float | None = None,
) -> dict[str, list[ET.Element]]:
    """Force every measure of every part to sum to exactly one bar.

    Args:
        char_measures: {part_name: [measure elements]}. Not mutated — measures are
            deep-copied before modification.
        bar_beats: Quarter-note beats per bar. Defaults to reading each measure's
            <time> signature (sticky), falling back to 4.0 (4/4).

    Returns:
        A new {part_name: [measures]} dict where every measure sums to exactly the
        bar length, every part keeps its measure count, and each part declares a
        single fine-grained <divisions> on its first measure.

    Diagnostics:
        Logs a warning when a measure is padded or trimmed beyond 10% of the bar length,
        which may indicate misalignment between OMR output and the printed score.
    """
    TOLERANCE_PCT = 0.10  # 10% of bar beats is considered small adjustment
    result: dict[str, list[ET.Element]] = {}

    for name, measures in char_measures.items():
        if not measures:
            result[name] = []
            continue

        src_div = _part_divisions(measures)
        work_div = math.lcm(src_div, MIN_WORK_DIVISIONS)
        scale_up = work_div // src_div
        beats_per_measure = _running_bar_beats(measures, bar_beats)

        out_measures: list[ET.Element] = []
        adjusted = 0
        large_adjustments = []  # Track measures with >TOLERANCE_PCT adjustment

        for idx, measure in enumerate(measures):
            new_m = copy.deepcopy(measure)
            target = round(beats_per_measure[idx] * work_div)
            bar_rest = _whole_bar_rest(new_m)
            if bar_rest is not None:
                _fill_bar_with_rest(bar_rest, target)
                out_measures.append(new_m)
                continue

            _scale_all_durations(new_m, scale_up)
            _rebuild_durations(new_m, work_div)
            if _span(new_m) > target and _restore_whole_bar_tuplet(
                new_m, Fraction(beats_per_measure[idx]).limit_denominator(64), work_div
            ):
                _rebuild_durations(new_m, work_div)
                log.info("enforce_bar_grid[%s] measure %d: restored whole-bar tuplet", name, idx + 1)

            span = _span(new_m)
            bar_beats_target = beats_per_measure[idx]

            if span == target:
                pass
            elif span == 0:
                _append_rest(new_m, target)
                adjusted += 1
                # Empty measure → padded entirely; always log
                large_adjustments.append((idx + 1, "padded", 0, bar_beats_target))
            elif span < target:
                added = target - span
                _append_rest(new_m, added)
                adjusted += 1
                # Check if padding exceeds tolerance
                added_beats = added / work_div
                if bar_beats_target > 0 and added_beats / bar_beats_target > TOLERANCE_PCT:
                    large_adjustments.append((idx + 1, "padded", span / work_div, bar_beats_target))
            else:  # span > target
                removed = span - target
                _trim_to(new_m, target)
                adjusted += 1
                # Check if trimming exceeds tolerance
                removed_beats = removed / work_div
                if bar_beats_target > 0 and removed_beats / bar_beats_target > TOLERANCE_PCT:
                    large_adjustments.append((idx + 1, "trimmed", span / work_div, bar_beats_target))

            out_measures.append(new_m)

        # Single canonical divisions for the whole part, declared once.
        for m in out_measures:
            _strip_divisions(m)
        _set_divisions(out_measures[0], work_div)

        if adjusted:
            log.info("enforce_bar_grid[%s]: regridded %d/%d measures (divisions=%d)",
                     name, adjusted, len(out_measures), work_div)

        # Log diagnostics for large adjustments (possible misalignment)
        if large_adjustments:
            for m_num, adj_type, actual_beats, target_beats in large_adjustments:
                log.warning(
                    "enforce_bar_grid[%s] measure %d: %s beyond tolerance "
                    "(actual=%.2f beats, target=%.2f beats, diff=%.2f%%)",
                    name, m_num, adj_type, actual_beats, target_beats,
                    abs(actual_beats - target_beats) / target_beats * 100 if target_beats else 0
                )

        result[name] = out_measures

    return result
