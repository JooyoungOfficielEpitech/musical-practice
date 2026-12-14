"""Put a treble staff in the octave its clef shows (core.clef_eight decides).

homr encodes notes under a treble-8vb clef an octave below the same notes
under a plain treble clef. When it misses the 8 (or invents one), every
note on the system is an octave off; the staff positions are right, so the
fix is to move the whole staff by an octave and correct the clef.
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET

log = logging.getLogger(__name__)

OCTAVE_DOWN = -1


def _is_treble(clef: ET.Element) -> bool:
    return clef.findtext("sign") == "G" and clef.findtext("line") == "2"


def _octave_change(clef: ET.Element) -> int:
    try:
        return int(clef.findtext("clef-octave-change") or 0)
    except ValueError:
        return 0


def _set_octave_change(clef: ET.Element, change: int) -> None:
    el = clef.find("clef-octave-change")
    if change == 0:
        if el is not None:
            clef.remove(el)
        return
    if el is None:
        el = ET.SubElement(clef, "clef-octave-change")
    el.text = str(change)


def _shift_staff(part: ET.Element, wanted: int) -> int:
    """Move notes under a treble clef to the wanted octave change; returns notes moved."""
    shift = 0  # octaves to add to the notes under the current clef
    moved = 0
    for measure in part.findall("measure"):
        for el in measure:
            if el.tag == "attributes":
                for clef in el.findall("clef"):
                    if _is_treble(clef):
                        shift = wanted - _octave_change(clef)
                        _set_octave_change(clef, wanted)
                    else:
                        shift = 0
            elif el.tag == "note" and shift:
                octave = el.find("pitch/octave")
                if octave is not None and (octave.text or "").strip().lstrip("-").isdigit():
                    octave.text = str(int(octave.text) + shift)
                    moved += 1
    return moved


def apply_octave_clef(xml: str, has_eight: bool | None) -> str:
    """Return the staff's MusicXML with treble clefs (and their notes) in the
    octave the image shows. Unchanged when unsure, when nothing disagrees, or
    when the XML can't be read."""
    if has_eight is None:
        return xml
    start = max(xml.find("<score-partwise"), 0)
    try:
        root = ET.fromstring(xml[start:])
    except ET.ParseError:
        return xml
    wanted = OCTAVE_DOWN if has_eight else 0
    clefs = [c for c in root.iter("clef") if _is_treble(c)]
    if all(_octave_change(c) == wanted for c in clefs):
        return xml
    moved = sum(_shift_staff(part, wanted) for part in root.findall("part"))
    log.warning("treble clef %s an 8 below: moved %d note(s) an octave",
                "has" if has_eight else "has no", moved)
    return xml[:start] + ET.tostring(root, encoding="unicode")
