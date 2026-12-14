"""Re-read systems whose clef homr misread as a C clef.

Singers' staves use treble or bass clef (often with an 8 below). homr 1.0
sometimes reads a bass-8vb clef as an alto clef, and then every pitch on that
system is read against the wrong clef: Hades' "keep your head" (C#3, E3 in
bass) came back as B3, D#4. The noteheads were read in the right places, so
the fix is to keep each note's staff position and read it against the clef
the part uses everywhere else.
"""

from __future__ import annotations

import copy
import logging
import xml.etree.ElementTree as ET
from collections import Counter

log = logging.getLogger(__name__)

STEPS = "CDEFGAB"
SHARP_ORDER = "FCGDAEB"
# Written pitch on each clef's reference line, as a diatonic index (step + 7 * octave).
CLEF_LINE_PITCH = {"G": 4 + 7 * 4, "F": 3 + 7 * 3, "C": 0 + 7 * 4}

Clef = tuple[str, int, int]  # sign, line, octave change


def _clef_of(el: ET.Element) -> Clef | None:
    sign = el.findtext("sign")
    if sign not in CLEF_LINE_PITCH:
        return None
    try:
        return sign, int(el.findtext("line") or 0), int(el.findtext("clef-octave-change") or 0)
    except ValueError:
        return None


def _middle_line(clef: Clef) -> int:
    sign, line, _ = clef
    return CLEF_LINE_PITCH[sign] + 2 * (3 - line)


def _key_alter(fifths: int, step: str) -> int:
    if fifths > 0 and step in SHARP_ORDER[:fifths]:
        return 1
    if fifths < 0 and step in SHARP_ORDER[::-1][:-fifths]:
        return -1
    return 0


def _clef_timeline(measures: list[ET.Element]) -> list[Clef | None]:
    current: Clef | None = None
    timeline = []
    for m in measures:
        for el in m.iter("clef"):
            current = _clef_of(el) or current
        timeline.append(current)
    return timeline


def _reread(pitch: ET.Element, wrong: Clef, right: Clef, fifths: int) -> None:
    step, octave = pitch.findtext("step"), int(pitch.findtext("octave"))
    alter_el = pitch.find("alter")
    alter = int(float(alter_el.text)) if alter_el is not None else 0
    written = STEPS.index(step) + 7 * octave - 7 * wrong[2]
    position = written - _middle_line(wrong)
    new = _middle_line(right) + position + 7 * right[2]
    new_step = STEPS[new % 7]
    # A printed accidental is absolute (sharp stays sharp); otherwise the key decides.
    new_alter = alter if alter != _key_alter(fifths, step) else _key_alter(fifths, new_step)
    pitch.find("step").text = new_step
    pitch.find("octave").text = str(new // 7)
    if alter_el is None and new_alter:
        alter_el = ET.Element("alter")
        pitch.insert(1, alter_el)
    if alter_el is not None:
        if new_alter:
            alter_el.text = str(new_alter)
        else:
            pitch.remove(alter_el)


def _set_clef(el: ET.Element, clef: Clef) -> None:
    for child in list(el):
        el.remove(child)
    ET.SubElement(el, "sign").text = clef[0]
    ET.SubElement(el, "line").text = str(clef[1])
    if clef[2]:
        ET.SubElement(el, "clef-octave-change").text = str(clef[2])


def _repair_part(name: str, measures: list[ET.Element]) -> list[ET.Element]:
    timeline = _clef_timeline(measures)
    usual = Counter(c for c in timeline if c is not None and c[0] != "C").most_common(1)
    if not usual:
        return measures  # no treble/bass anywhere: a C clef here is real
    right = usual[0][0]
    fifths = 0
    fixed = 0
    out = []
    for m, clef in zip(measures, timeline):
        m = copy.deepcopy(m)
        key = m.find(".//key/fifths")
        if key is not None and key.text and key.text.lstrip("-").isdigit():
            fifths = int(key.text)
        if clef is not None and clef[0] == "C":
            for pitch in m.iter("pitch"):
                _reread(pitch, clef, right, fifths)
            for el in m.iter("clef"):
                _set_clef(el, right)
            fixed += 1
        out.append(m)
    if fixed:
        log.warning("%s: %d measure(s) read under a C clef, re-read as %s", name, fixed, right)
    return out


def repair_misread_clefs(parts: dict[str, list[ET.Element]]) -> dict[str, list[ET.Element]]:
    """Return copies of vocal parts with C-clef systems re-read under the part's usual clef."""
    return {name: _repair_part(name, measures) for name, measures in parts.items()}
