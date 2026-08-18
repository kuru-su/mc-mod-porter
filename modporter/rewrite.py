"""Applies modporter/rules/ to a decompiled source tree.

Deliberately conservative: only .java files, only rules whose
file_must_contain pattern actually matches, and every applied change is
recorded (rule id + file) so the result is auditable rather than a silent
transform. See rules/__init__.py's module docstring for the bar a rule has
to clear to be added here at all.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from modporter.rules import RULES, Rule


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
