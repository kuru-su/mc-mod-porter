"""Applies modporter/rules/ to a decompiled source tree.

Deliberately conservative: only .java files, only rules whose
file_must_contain pattern actually matches, and every applied change is
recorded (rule id + file) so the result is auditable rather than a silent
transform. See rules/__init__.py's module docstring for the bar a rule has
to clear to be added here at all.

Also includes fix_mixin_self_casts(), a distinct transform (not a Rule —
its target text varies per file, so it can't be a fixed substitution pair)
for a decompiler artifact rather than a version-porting change: Vineflower
decompiles Mixin's well-known `(Target)(Object)this` idiom (needed because a
Mixin class has no real compile-time relationship to its target — that only
exists via Mixin's runtime bytecode transform) down to the simpler `(Target)
this`, which then correctly fails to compile. Found while porting Lithium
(a mod that uses this idiom extensively). Scoped strictly to casts of the
literal token `this` matching the file's own @Mixin(...) target — provably
safe (reproduces the original bytecode) — not to arbitrary "incompatible
types" errors, some of which are genuine breaking changes needing real
attention (see the Pair-type rule in rules/__init__.py for a contrasting
example of a different, non-cast kind of fix)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from modporter.rules import RULES, Rule

_MIXIN_TARGET_RE = re.compile(r"@Mixin\(\s*([\w.]+)\.class\s*\)")


@dataclass
class AppliedChange:
    rule_id: str
    file: Path


@dataclass
class RewriteReport:
    applied: list[AppliedChange] = field(default_factory=list)

    def summary_line(self) -> str:
        if not self.applied:
            return "0 rules applied"
        by_rule: dict[str, int] = {}
        for change in self.applied:
            by_rule[change.rule_id] = by_rule.get(change.rule_id, 0) + 1
        parts = [f"{rule_id} x{count}" for rule_id, count in by_rule.items()]
        return f"{len(self.applied)} change(s): " + ", ".join(parts)


def apply_rules(source_dir: Path, rules: list[Rule] = RULES) -> RewriteReport:
    """Walks source_dir's .java files and applies every matching rule.
    Modifies files in place — call this on a copy/scaffolded project, not
    your only copy of anything."""
    source_dir = Path(source_dir)
    report = RewriteReport()

    for java_file in source_dir.rglob("*.java"):
        text = java_file.read_text(encoding="utf-8")
        original_text = text

        for rule in rules:
            if not rule.file_must_contain.search(text):
                continue
            for pattern, replacement in rule.substitutions:
                text = pattern.sub(replacement, text)
            report.applied.append(AppliedChange(rule_id=rule.id, file=java_file))

        if text != original_text:
            java_file.write_text(text, encoding="utf-8")

    return report


def fix_mixin_self_casts(source_dir: Path) -> RewriteReport:
    """Finds classes annotated @Mixin(Target.class) that cast `this`
    directly to Target's simple name (e.g. `(Target)this`) and rewrites to
    `(Target)(Object)this` — restoring the double-cast idiom Vineflower's
    decompilation strips out. See module docstring for why this is safe
    when scoped this narrowly."""
    source_dir = Path(source_dir)
    report = RewriteReport()

    for java_file in source_dir.rglob("*.java"):
        text = java_file.read_text(encoding="utf-8")
        original_text = text

        for match in _MIXIN_TARGET_RE.finditer(original_text):
            target_fqn = match.group(1)
            simple_name = target_fqn.rsplit(".", 1)[-1]
            # Only touch a *direct* cast of `this` — not `(Target)(Object)this`
            # (already fixed) and not casts of anything else, which could be
            # a genuine type error rather than this specific decompiler artifact.
            pattern = re.compile(rf"\({re.escape(simple_name)}\)this\b")
            new_text, count = pattern.subn(f"({simple_name})(Object)this", text)
            if count:
                text = new_text
                for _ in range(count):
                    report.applied.append(
                        AppliedChange(rule_id="mixin-self-cast-decompiler-artifact", file=java_file)
                    )

        if text != original_text:
            java_file.write_text(text, encoding="utf-8")

    return report
