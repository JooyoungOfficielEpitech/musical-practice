"""One part per character, however its staff label was spelled.

Vocal scores print the full name on a character's first system ("Hades") and
an abbreviation afterwards ("Had."), and label OCR can clip a long name
("Persepho"). Keyed by raw label, one character becomes several parts and
the app plays half of the role under each.
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

# A shorter spelling must keep this many letters to join a longer one
# ("Had." -> "Hades"), unless a number pins it ("W.1" -> "Worker 1").
MIN_PREFIX_LETTERS = 3


def _key(name: str) -> tuple[str, str]:
    letters = "".join(c for c in name.lower() if c.isalpha())
    digits = "".join(re.findall(r"\d", name))
    return letters, digits


def _same_character(a: str, b: str) -> bool:
    (la, da), (lb, db) = _key(a), _key(b)
    if da != db or not la or not lb:
        return False
    short, long_ = sorted((la, lb), key=len)
    if not long_.startswith(short):
        return False
    return len(short) >= MIN_PREFIX_LETTERS or bool(da)


def canonical_names(system_counts: dict[str, int]) -> dict[str, str]:
    """Map every label to the spelling its character's part will use.

    Labels join when one is a prefix of the other (letters only, numbers must
    match). A short label that could belong to two different characters
    ("Mar." for "Marius" and "Marguerite") is left alone. The part keeps the
    spelling seen on the most systems, the longer one on a tie.
    """
    names = list(system_counts)
    parent = {n: n for n in names}

    def find(n: str) -> str:
        while parent[n] != n:
            n = parent[n]
        return n

    for a in names:
        longer = [b for b in names if b != a and _same_character(a, b)
                  and len(_key(b)[0]) >= len(_key(a)[0])]
        if any(not _same_character(x, y) for x in longer for y in longer if x != y):
            continue  # ambiguous abbreviation
        for b in longer:
            parent[find(a)] = find(b)

    groups: dict[str, list[str]] = {}
    for n in names:
        groups.setdefault(find(n), []).append(n)
    mapping: dict[str, str] = {}
    for members in groups.values():
        best = max(members, key=lambda n: (system_counts[n], len(n)))
        for n in members:
            mapping[n] = best
        if len(members) > 1:
            log.info("part names %s -> %s", sorted(members), best)
    return mapping


def merge_character_systems(char_sys: dict[str, dict[int, list]]) -> dict[str, dict[int, list]]:
    """Regroup {label: {system: measures}} under canonical character names.

    If two spellings claim the same system, the canonical spelling's staff wins.
    """
    mapping = canonical_names({name: len(systems) for name, systems in char_sys.items()})
    merged: dict[str, dict[int, list]] = {}
    ordered = sorted(char_sys, key=lambda n: mapping[n] != n)  # canonical first
    for name in ordered:
        target = merged.setdefault(mapping[name], {})
        for sys_idx, measures in char_sys[name].items():
            if sys_idx in target:
                log.warning("system %d labelled both %s and %s; keeping %s",
                            sys_idx, name, mapping[name], mapping[name])
                continue
            target[sys_idx] = measures
    return merged
