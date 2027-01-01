"""Orchestrates the external tools (mergetool, tiny-remapper) that turn a
Fabric mod jar's distributed Intermediary names into human-readable ones.

Mods using Mixin declare @Shadow members and string selectors that a bytecode
remapper leaves alone. Those are finished on the decompiled source afterwards,
see mixins.py.
"""

from __future__ import annotations

import os
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

from modporter import ModPorterError, fabric_mappings, mappings, tools
from modporter.classfile import JarSymbolSummary, summarize_jar_symbols
from modporter.net import write_atomic


class RemapError(ModPorterError):
    """Raised when an external tool invocation fails. Carries its stderr so
    the caller isn't left guessing why."""


@dataclass
class RemapReport:
    output_jar: Path
    before: JarSymbolSummary
    after: JarSymbolSummary

    @property
    def unresolved_symbols(self) -> set[str]:
        """Symbols that still look obfuscated/intermediate after remapping —
        expected to be near-empty, and when non-empty is very often Mixin
        @Shadow members (see module docstring), not a remap failure."""
        return set(self.after.srg_symbols) | set(self.after.intermediary_method_symbols) | set(
            self.after.intermediary_field_symbols
        )

    def summary_line(self) -> str:
        before_count = (
            len(self.before.srg_symbols)
            + len(self.before.intermediary_method_symbols)
            + len(self.before.intermediary_field_symbols)
        )
        after_count = len(self.unresolved_symbols)
        resolved = before_count - after_count
        return f"{resolved}/{before_count} symbols resolved to human-readable names"


def _run(tool_name: str, args: list[str], tools_dir: Path, step_description: str):
    result = tools.run_tool(tool_name, args, tools_dir=tools_dir)
    if result.returncode != 0:
        raise RemapError(
            f"{step_description} failed (tool={tool_name}, exit={result.returncode}):\n"
            f"{result.stderr[-4000:]}"
        )
    return result


def _cached(dest: Path, produce) -> Path:
    """Runs produce(tmp_path) unless dest exists. The tool writes to a
    temporary name, so a killed run never leaves a broken jar as a cache hit."""
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f"{dest.stem}.{os.getpid()}.tmp.jar")
        try:
            produce(tmp)
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
    return dest


def _unbundled_server_jar(version_id: str, cache_dir: Path) -> Path:
    """Since 1.18 the server download is a launcher with the real server jar
    inside, under META-INF/versions/."""
    server = mappings.fetch_vanilla_jar(version_id, "server", cache_dir)
    with zipfile.ZipFile(server) as zf:
        inner = [n for n in zf.namelist() if re.fullmatch(r"META-INF/versions/.+\.jar", n)]
        if not inner:
            return server
        dest = cache_dir / "vanilla" / f"{version_id}-server-unbundled.jar"
        if not dest.exists():
            write_atomic(dest, zf.read(inner[0]))
        return dest


def build_joined_vanilla_jar(
    version_id: str, cache_dir: Path = mappings.DEFAULT_CACHE_DIR, tools_dir: Path = tools.DEFAULT_TOOLS_DIR
) -> Path:
    """Downloads vanilla client+server jars and merges them via Forge's
    mergetool into the "joined" jar both loaders' mapping data is keyed
    against. Cached — this and its inputs total ~90MB, not worth repeating."""
    def merge(out: Path) -> None:
        client = mappings.fetch_vanilla_jar(version_id, "client", cache_dir)
        server = _unbundled_server_jar(version_id, cache_dir)
        _run(
            "mergetool",
            ["--merge", "--client", str(client), "--server", str(server), "--output", str(out), "--ann", "API"],
            tools_dir,
            f"merging client+server jars for {version_id}",
        )

    return _cached(cache_dir / "vanilla" / f"{version_id}-joined.jar", merge)


# --- Fabric pipeline ---------------------------------------------------------


def build_intermediary_vanilla_jar(
    version_id: str, cache_dir: Path = mappings.DEFAULT_CACHE_DIR, tools_dir: Path = tools.DEFAULT_TOOLS_DIR
) -> Path:
    """The joined vanilla jar, remapped official(obf) -> intermediary. Used
    as the classpath/library reference when remapping a Fabric mod jar (mod
    bytecode references classes by intermediary name; tiny-remapper needs
    inheritance info in that same namespace to resolve overrides/hierarchy)."""
    def remap(out: Path) -> None:
        joined = build_joined_vanilla_jar(version_id, cache_dir, tools_dir)
        fabric_mappings.fetch_intermediary_tiny(version_id, cache_dir)
        intermediary_tiny = cache_dir / "fabric" / "tiny" / f"intermediary-{version_id}.tiny"
        _run(
            "tiny-remapper",
            [str(joined), str(out), str(intermediary_tiny), "official", "intermediary"],
            tools_dir,
            f"remapping vanilla jar to intermediary for {version_id}",
        )

    return _cached(cache_dir / "fabric" / "vanilla" / f"{version_id}-intermediary.jar", remap)


def target_minecraft_jar(
    target_version_id: str,
    cache_dir: Path = mappings.DEFAULT_CACHE_DIR,
    tools_dir: Path = tools.DEFAULT_TOOLS_DIR,
) -> Path:
    """The target's Minecraft jar with readable names, as decompiler context."""
    if mappings.is_unobfuscated(target_version_id):
        return mappings.fetch_vanilla_jar(target_version_id, "client", cache_dir)
    tiny = fabric_mappings.named_tiny_path(target_version_id, cache_dir)

    def remap(out: Path) -> None:
        intermediary = build_intermediary_vanilla_jar(target_version_id, cache_dir, tools_dir)
        _run(
            "tiny-remapper",
            [str(intermediary), str(out), str(tiny), "intermediary", "named"],
            tools_dir,
            f"naming vanilla jar for {target_version_id}",
        )

    return _cached(cache_dir / "fabric" / "vanilla" / f"{tiny.stem}-named.jar", remap)


def port_fabric_mod_source(
    mod_jar_path: Path,
    target_version_id: str,
    cache_dir: Path = mappings.DEFAULT_CACHE_DIR,
    tools_dir: Path = tools.DEFAULT_TOOLS_DIR,
    output_path: Path | None = None,
) -> RemapReport:
    """Renames a Fabric mod jar's Intermediary symbols straight to the
    *target* version's readable names, skipping the mod's original version.

    Intermediary IDs are designed to stay identical across versions for
    members that persist (`method_7589` is `method_7589` from 1.15.2 through
    1.16.5), so any plain rename between the two versions resolves for free.
    What it does not hide is a real API change: a removed member or a changed
    signature still shows up as a compile error, which is correct.
    """
    mod_jar_path = Path(mod_jar_path)
    before = summarize_jar_symbols(mod_jar_path)
    # A mod built for 26.1+ already uses Mojang's names.
    if before.minecraft_class_refs and not before.looks_like_fabric_intermediary:
        if not mappings.is_unobfuscated(target_version_id):
            raise RemapError(
                f"{mod_jar_path.name} is built for Minecraft 26.1 or newer. Porting it back "
                f"to {target_version_id} is not supported: older versions use different names."
            )
        return RemapReport(output_jar=mod_jar_path, before=before, after=before)

    version_id = fabric_mappings.mapping_version(target_version_id)
    vanilla_intermediary = build_intermediary_vanilla_jar(version_id, cache_dir, tools_dir)
    tiny = fabric_mappings.named_tiny_path(target_version_id, cache_dir)
    if output_path is None:
        output_path = mod_jar_path.parent / f"{mod_jar_path.stem}-named.jar"

    _run(
        "tiny-remapper",
        [str(mod_jar_path), str(output_path), str(tiny), "intermediary", "named", str(vanilla_intermediary)],
        tools_dir,
        f"remapping {mod_jar_path.name} for {target_version_id}",
    )
    return RemapReport(output_jar=output_path, before=before, after=summarize_jar_symbols(output_path))
