"""Decide which notes homr read are the x-heads found in the image.

homr's MusicXML has no x coordinates, so the x-heads have to be matched to
notes by position. Spreading them evenly over the whole system went wrong as
soon as spoken and sung bars were mixed. Barlines are easy to find in the
image and homr gives one <measure> per bar, so the match is made bar by bar:
a bar whose every note has an x is spoken; inside a mixed bar each x takes
the note closest to its position, in order.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

Span = tuple[float, float]


def _duration(el: ET.Element) -> int:
    try:
        return int(float((el.findtext("duration") or "0").strip() or 0))
    except ValueError:
        return 0


def _pitched_positions(measure: ET.Element) -> tuple[list[ET.Element], list[float]]:
    """Pitched notes of the measure and where each sits in the bar (0-1), in time order.

    A note owns the stretch of the bar from its onset to its end; its middle
    is a better guess at the head's position than the onset, because the
    first head sits after the barline (and in a system's first bar, after
    the key and time signature). Chord tones and grace notes take no x of
    their own. A second voice (after <backup>) is merged in by time.
    """
    placed: list[tuple[float, ET.Element]] = []
    t = longest = 0
    for el in measure:
        if el.tag in ("backup", "forward"):
            t += _duration(el) if el.tag == "forward" else -_duration(el)
        elif el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
            dur = _duration(el)
            if el.find("pitch") is not None:
                placed.append((t + dur / 2, el))
            t += dur
        longest = max(longest, t)
    total = longest or 1
    placed.sort(key=lambda p: p[0])  # stable: document order breaks ties
    return [el for _, el in placed], [m / total for m, _ in placed]


def _match_in_order(xs: list[float], ns: list[float]) -> list[int]:
    """Indices into ns, one per x, increasing, minimising total distance.
    With at least as many x's as notes, every note is taken."""
    k, n = len(xs), len(ns)
    if k >= n:
        return list(range(n))
    inf = float("inf")
    cost = [[inf] * (n + 1) for _ in range(k + 1)]
    cost[0] = [0.0] * (n + 1)
    for i in range(1, k + 1):
        for j in range(i, n + 1):
            cost[i][j] = min(cost[i][j - 1], cost[i - 1][j - 1] + abs(xs[i - 1] - ns[j - 1]))
    picked, i, j = [], k, n
    while i:
        if cost[i][j] == cost[i][j - 1] and j > i:
            j -= 1
        else:
            picked.append(j - 1)
            i, j = i - 1, j - 1
    return picked[::-1]


def _span_index(x: float, spans: list[Span]) -> int:
    for i, (left, right) in enumerate(spans):
        if left <= x < right:
            return i
    return 0 if x < spans[0][0] else len(spans) - 1


def notes_to_mark_by_measure(
    measures: list[ET.Element], x_positions: list[int], spans: list[Span]
) -> list[ET.Element] | None:
    """The notes to mark as x-heads, or None when bars and measures don't line up."""
    if not spans or len(spans) != len(measures):
        return None
    per_bar: list[list[float]] = [[] for _ in spans]
    for x in sorted(x_positions):
        per_bar[_span_index(x, spans)].append(x)

    chosen: list[ET.Element] = []
    for measure, (left, right), xs in zip(measures, spans, per_bar):
        if not xs:
            continue
        notes, positions = _pitched_positions(measure)
        width = (right - left) or 1.0
        fractions = [(x - left) / width for x in xs]
        chosen.extend(notes[i] for i in _match_in_order(fractions, positions))
    return chosen
