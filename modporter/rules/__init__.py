"""Curated, per-change rules for known-breaking API changes between
Minecraft versions.

Each rule here is something we've *actually seen* break a real port and
verified the fix for — not a speculative "this API probably changed"
guess. That's a deliberately high bar: a wrong automatic rewrite is worse
than no rewrite (it turns a visible compile error into a silent bug), so
this list should stay small and grow only from real findings, the way
rules.py's first entry did (see FoodHelper.java's Pair type change,
found and verified during AppleSkin's real 1.15.2->1.16.5 port).

A rule is deliberately *not* a blind project-wide regex substitution: it's
scoped to files that show the specific symptom (e.g. the old import), to
keep the blast radius limited to files that plausibly need it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    id: str
    description: str
    # First release with the change: a port to anything older must not get it.
    min_target: tuple[int, ...]
    # Only consider applying this rule to a file if all of these match
    # somewhere in it — keeps rules scoped rather than global.
    file_must_contain: tuple[re.Pattern, ...]
    # (pattern, replacement) pairs applied in order via re.sub, only to
    # files that passed file_must_contain.
    substitutions: tuple[tuple[re.Pattern, str], ...]
    # Free-text explanation of *why* this is believed safe to automate,
    # shown in the rewrite report so it's auditable, not a black box.
    rationale: str


RULES: list[Rule] = [
    Rule(
        id="fabric-1.16-fooddata-pair-type",
        description=(
            "FoodComponent.getStatusEffects() switched from returning "
            "org.apache.commons.lang3.tuple.Pair to com.mojang.datafixers.util.Pair "
            "around the 1.16 Fabric API update."
        ),
        min_target=(1, 16),
        # getStatusEffects too: a mod may use commons-lang3's Pair for itself.
        file_must_contain=(
            re.compile(r"import org\.apache\.commons\.lang3\.tuple\.Pair;"),
            re.compile(r"\.getStatusEffects\(\)"),
        ),
        substitutions=(
            (
                re.compile(r"import org\.apache\.commons\.lang3\.tuple\.Pair;"),
                "import com.mojang.datafixers.util.Pair;",
            ),
            (re.compile(r"\.getLeft\(\)"), ".getFirst()"),
            (re.compile(r"\.getRight\(\)"), ".getSecond()"),
        ),
        rationale=(
            "Verified against AppleSkin's real 1.16.5 source and by hitting the "
            "exact 'incompatible types' compile error during a real 1.15.2->1.16.5 "
            "port. Scoped to files that import the old commons-lang3 Pair "
            "and read a food's status effects, so unrelated Pair usages stay untouched."
        ),
    ),
]
