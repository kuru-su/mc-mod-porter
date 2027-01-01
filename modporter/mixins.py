"""Finishes name translation that a bytecode remapper can't do: Mixin.

Mixins name their targets in two ways tiny-remapper leaves alone:

  - @Shadow members keep the target's Intermediary name (`field_2042`).
  - Annotation strings (`@Inject(method = "tick")`) keep the *original
    developer's* name, and a separate "refmap" JSON in the jar says which
    Intermediary member each string means.

Left as they are, the port compiles but crashes on start, because the strings
and the refmap still describe the old version. So we resolve every string
through the refmap, write the target version's name into the source, and drop
the refmap. Loom then remaps the annotations itself when it builds the jar.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from modporter.fabric_mappings import NameTranslator

_STRING_RE = re.compile(r'("(?:[^"\\\n]|\\.)*")')


@dataclass
class MixinReport:
    resolved: int = 0
    # (source file, what couldn't be resolved)
    unresolved: list[tuple[str, str]] = field(default_factory=list)

    def summary_line(self) -> str:
        return f"{self.resolved} reference(s) updated, {len(self.unresolved)} missing in target"


def read_mod_json(path: Path) -> dict:
    """Mod loaders accept raw line breaks inside JSON strings, and mods use
    them, so parse leniently."""
    return json.loads(path.read_text(encoding="utf-8-sig"), strict=False)


def write_mod_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _target_reference(value: str, translator: NameTranslator) -> str:
    """Turns a refmap value into the string to write in the source. Selectors
    with an owner (`Lowner;name(desc)`) stay complete; without one they belong
    to @Accessor/@Invoker, which take a bare name."""
    translated = translator.translate(value)
    if not re.match(r"L[^;]+;[^;]", translated):
        translated = re.split(r"[:(]", translated, maxsplit=1)[0]
    return translated


def _apply_refmap(source_dir: Path, refmap: dict, translator: NameTranslator, report: MixinReport):
    for class_name, references in refmap.get("mappings", {}).items():
        source = source_dir / (class_name.split("$")[0] + ".java")
        if not source.is_file():
            continue
        text = source.read_text(encoding="utf-8")
        for original, value in references.items():
            literal = f'"{original}"'
            if literal not in text:
                continue
            target = _target_reference(value, translator)
            if translator.missing(target):
                report.unresolved.append((source.relative_to(source_dir).as_posix(), original))
            else:
                text = text.replace(literal, f'"{target}"')
                report.resolved += 1
        source.write_text(text, encoding="utf-8")


def _mixin_configs(source_dir: Path) -> list[Path]:
    """Mixin config files declared in fabric.mod.json that exist in the jar."""
    metadata = source_dir / "fabric.mod.json"
    if not metadata.exists():
        return []
    entries = read_mod_json(metadata).get("mixins", [])
    names = [e["config"] if isinstance(e, dict) else e for e in entries]
    return [p for n in names if (p := source_dir / n).is_file() and _inside(p, source_dir)]


def _inside(path: Path, root: Path) -> bool:
    return path.resolve().is_relative_to(root.resolve())


def finish_names(source_dir: Path, translator: NameTranslator) -> MixinReport:
    """Updates a decompiled source tree in place. See the module docstring."""
    source_dir = Path(source_dir)
    report = MixinReport()

    refmaps = set()
    for config_path in _mixin_configs(source_dir):
        config = read_mod_json(config_path)
        refmap_name = config.pop("refmap", None)
        if refmap_name:
            refmap_path = source_dir / refmap_name
            if refmap_path.is_file() and _inside(refmap_path, source_dir):
                refmaps.add(refmap_path)
            write_mod_json(config_path, config)
    for refmap_path in sorted(refmaps):
        _apply_refmap(source_dir, read_mod_json(refmap_path), translator, report)
        refmap_path.unlink()

    for java_file in source_dir.rglob("*.java"):
        original = java_file.read_text(encoding="utf-8")
        if "@Mixin(" in original:
            # Jars built by newer Loom have no refmap: their annotation
            # strings already hold Intermediary names.
            text = translator.translate(original)
            name = java_file.relative_to(source_dir).as_posix()
            report.unresolved += [(name, missing) for missing in translator.missing(text)]
        else:
            # Outside Mixins, Intermediary names in strings are for runtime
            # reflection and must stay.
            parts = _STRING_RE.split(original)
            parts[::2] = [translator.members(code) for code in parts[::2]]
            text = "".join(parts)
        if text != original:
            java_file.write_text(text, encoding="utf-8")
    return report
