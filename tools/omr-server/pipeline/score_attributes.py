"""One consistent meter, clef and key story for a merged multi-part score.

homr reads every cropped staff on its own, so each crop restates clef, key and
time at its first measure. When the time signature isn't printed on the crop
(it usually appears once, at the top of the song), homr guesses one from the
measure lengths, and a crop of whole-measure rests comes back as 4/4 whatever
the song is in. Merged as-is, one part switches meter while the others don't;
the app schedules every part independently, so the parts drift apart.

This module runs after align_and_flatten (all parts have the same measure
count) and before enforce_bar_grid (which reads each part's <time>):

1. Decide one meter timeline for the whole score. At every measure where some
   part declares a time signature, keep the running meter unless the notes in
   that stretch fit another declared meter better.
2. Write that timeline into every part: a <time> on measure 1 and wherever the
   meter changes, nowhere else.
3. Drop clef/key restatements that change nothing, and give a part that enters
   late its first clef and key on measure 1, so its leading rest padding isn't
   drawn in a default treble clef, C major.
"""

from __future__ import annotations

import copy
import xml.etree.ElementTree as ET
from fractions import Fraction

from pipeline.measure_grid import _notation_beats

TimeSig = tuple[str, str]

# MusicXML <attributes> child order (partwise DTD).
ATTRIBUTE_ORDER = (
    "footnote", "level", "divisions", "key", "time", "staves", "part-symbol",
    "instruments", "clef", "staff-details", "transpose", "directive", "measure-style",
)


def _time_sig(time_el: ET.Element) -> TimeSig:
    return (time_el.findtext("beats", ""), time_el.findtext("beat-type", ""))


def _bar_quarters(sig: TimeSig) -> Fraction | None:
    try:
        beats, beat_type = int(sig[0]), int(sig[1])
    except ValueError:
        return None
    return Fraction(4 * beats, beat_type) if beat_type > 0 else None


def _content_quarters(measure: ET.Element) -> Fraction | None:
    """Notated length of the measure's main voice, or None when it carries no evidence.

    Rest-only measures are no evidence: homr sizes whole-measure rests to the
    meter it guessed, so counting them would just echo the guess.
    """
    total = Fraction(0)
    has_sound = False
    for note in measure:
        if note.tag == "backup":
            break  # later voices overlay the bar, they don't extend it
        if note.tag != "note" or note.find("chord") is not None or note.find("grace") is not None:
            continue
        beats = _notation_beats(note)
        if beats is None:
            return None
        if note.find("rest") is None:
            has_sound = True
        total += beats
    return total if has_sound else None


def _declared_at(parts: dict[str, list[ET.Element]], names: list[str], i: int) -> list[TimeSig]:
    declared = []
    for name in names:
        measures = parts[name]
        if i < len(measures):
            time_el = measures[i].find(".//time")
            if time_el is not None:
                declared.append(_time_sig(time_el))
    return declared


def _support(sig: TimeSig, parts, names, start: int, end: int) -> int:
    """How many measures in [start, end), across parts, have exactly one bar of notes."""
    bar = _bar_quarters(sig)
    if bar is None:
        return 0
    count = 0
    for name in names:
        for measure in parts[name][start:end]:
            if _content_quarters(measure) == bar:
                count += 1
    return count


def _choose_meter(
    current: TimeSig | None, declared: list[TimeSig], parts, names, start: int, end: int
) -> TimeSig:
    candidates = list(dict.fromkeys(([current] if current else []) + declared))
    support = {sig: _support(sig, parts, names, start, end) for sig in candidates}
    best = max(support.values())
    tied = [sig for sig in candidates if support[sig] == best]
    if current in tied:
        return current
    return max(tied, key=lambda sig: (declared.count(sig), -declared.index(sig)))


def shared_meter_timeline(parts: dict[str, list[ET.Element]]) -> list[TimeSig | None]:
    """The time signature in force at every measure index, shared by all parts."""
    names = sorted(parts)
    length = max((len(m) for m in parts.values()), default=0)
    boundaries = [i for i in range(length) if _declared_at(parts, names, i)]
    timeline: list[TimeSig | None] = [None] * length
    current: TimeSig | None = None
    for idx, start in enumerate(boundaries):
        end = boundaries[idx + 1] if idx + 1 < len(boundaries) else length
        current = _choose_meter(current, _declared_at(parts, names, start), parts, names, start, end)
        timeline[start:end] = [current] * (end - start)
    if boundaries:
        timeline[: boundaries[0]] = [timeline[boundaries[0]]] * boundaries[0]
    return timeline


def _leading_attributes(measure: ET.Element) -> ET.Element:
    """The <attributes> before the measure's first note, created at the front if absent."""
    for child in measure:
        if child.tag == "attributes":
            return child
        if child.tag in ("note", "backup", "forward"):
            break
    attrs = ET.Element("attributes")
    measure.insert(0, attrs)
    return attrs


def _insert_ordered(attrs: ET.Element, child: ET.Element) -> None:
    rank = ATTRIBUTE_ORDER.index(child.tag)
    for pos, existing in enumerate(attrs):
        if existing.tag in ATTRIBUTE_ORDER and ATTRIBUTE_ORDER.index(existing.tag) > rank:
            attrs.insert(pos, child)
            return
    attrs.append(child)


def _remove_children(measure: ET.Element, tag: str) -> None:
    for attrs in measure.findall("attributes"):
        for child in attrs.findall(tag):
            attrs.remove(child)
        if len(attrs) == 0:
            measure.remove(attrs)


def _clef_sig(clef: ET.Element) -> tuple:
    return (
        clef.get("number", "1"),
        clef.findtext("sign"),
        clef.findtext("line"),
        clef.findtext("clef-octave-change", "0"),
    )


def _key_sig(key: ET.Element) -> tuple:
    return (key.get("number", "all"), key.findtext("fifths"), key.findtext("mode"))


def _drop_restatements(measures: list[ET.Element], tag: str, slot, sig) -> None:
    """Keep a clef/key element only where it differs from the one in force."""
    in_force: dict[str, tuple] = {}
    for measure in measures:
        for attrs in measure.findall("attributes"):
            for el in attrs.findall(tag):
                key, value = slot(el), sig(el)
                if in_force.get(key) == value:
                    attrs.remove(el)
                else:
                    in_force[key] = value
            if len(attrs) == 0:
                measure.remove(attrs)


def _hoist_first(measures: list[ET.Element], tag: str) -> None:
    """Copy the part's first clef/key onto measure 1 when measure 1 has none."""
    if not measures or measures[0].find(f".//{tag}") is not None:
        return
    first = next((m.find(f".//{tag}") for m in measures if m.find(f".//{tag}") is not None), None)
    if first is not None:
        _insert_ordered(_leading_attributes(measures[0]), copy.deepcopy(first))


def _time_templates(parts: dict[str, list[ET.Element]]) -> dict[TimeSig, ET.Element]:
    """First <time> element seen for each signature (keeps attributes like symbol)."""
    templates: dict[TimeSig, ET.Element] = {}
    for name in sorted(parts):
        for measure in parts[name]:
            for time_el in measure.iter("time"):
                templates.setdefault(_time_sig(time_el), time_el)
    return templates


def unify_score_attributes(parts: dict[str, list[ET.Element]]) -> dict[str, list[ET.Element]]:
    """Return deep-copied parts sharing one meter timeline, without redundant restatements."""
    timeline = shared_meter_timeline(parts)
    templates = _time_templates(parts)
    result: dict[str, list[ET.Element]] = {}
    for name, measures in parts.items():
        new_measures = [copy.deepcopy(m) for m in measures]
        for measure in new_measures:
            _remove_children(measure, "time")
        previous: TimeSig | None = None
        for i, measure in enumerate(new_measures):
            sig = timeline[i] if i < len(timeline) else previous
            if sig is not None and sig != previous:
                _insert_ordered(_leading_attributes(measure), copy.deepcopy(templates[sig]))
            previous = sig
        for tag in ("clef", "key"):
            _hoist_first(new_measures, tag)
        _drop_restatements(new_measures, "clef", lambda el: el.get("number", "1"), _clef_sig)
        _drop_restatements(new_measures, "key", lambda el: el.get("number", "all"), _key_sig)
        result[name] = new_measures
    return result
