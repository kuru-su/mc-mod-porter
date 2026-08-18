"""Orchestrates the external tools (mergetool, installertools, FART,
tiny-remapper) that bridge a mod jar's real, distributed bytecode symbols to
human-readable names — for both Fabric (Intermediary/Yarn) and Forge
(SRG/Mojang-official).

This is the code form of a pipeline validated by hand against a real mod
(AppleSkin) across both loaders. See the Fabric section for the primary,
more thoroughly exercised path (prioritized per project direction), and the
Forge section below it for the SRG-bridging equivalent.

Known limitation, found during that validation and worth restating here
rather than only in a docstring nobody reads: mods using Mixin (common,
especially on Fabric) declare @Shadow members whose *names* are the
target-resolution mechanism, backed by a separate "refmap" JSON. A generic
bytecode remapper correctly does not rename these — which means a Mixin
mod's remap output will have a small number of intermediary/SRG-looking
names left over by design, not by bug. `RemapReport` surfaces this via
`unresolved_symbols` so callers can see it rather than assume 100% or treat
it as failure.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from modporter import fabric_mappings, mappings, tools
from modporter.classfile import JarSymbolSummary, summarize_jar_symbols


class RemapError(Exception):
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
    result = tools.run_tool(tool_name, args, tools_dir=tools_dir, check=False)
    if result.returncode != 0:
        raise RemapError(
            f"{step_description} failed (tool={tool_name}, exit={result.returncode}):\n"
            f"{result.stderr[-4000:]}"
        )
    return result


def build_joined_vanilla_jar(
    version_id: str, cache_dir: Path = mappings.DEFAULT_CACHE_DIR, tools_dir: Path = tools.DEFAULT_TOOLS_DIR
) -> Path:
    """Downloads vanilla client+server jars and merges them via Forge's
    mergetool into the "joined" jar both loaders' mapping data is keyed
    against. Cached — this and its inputs total ~90MB, not worth repeating."""
    dest = cache_dir / "vanilla" / f"{version_id}-joined.jar"
    if dest.exists():
        return dest

    client = mappings.fetch_vanilla_jar(version_id, "client", cache_dir)
    server = mappings.fetch_vanilla_jar(version_id, "server", cache_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _run(
        "mergetool",
        ["--merge", "--client", str(client), "--server", str(server), "--output", str(dest), "--ann", "API"],
        tools_dir,
        f"merging client+server jars for {version_id}",
    )
    return dest


# --- Fabric pipeline ---------------------------------------------------------


def build_intermediary_vanilla_jar(
    version_id: str, cache_dir: Path = mappings.DEFAULT_CACHE_DIR, tools_dir: Path = tools.DEFAULT_TOOLS_DIR
) -> Path:
    """The joined vanilla jar, remapped official(obf) -> intermediary. Used
    as the classpath/library reference when remapping a Fabric mod jar (mod
    bytecode references classes by intermediary name; tiny-remapper needs
    inheritance info in that same namespace to resolve overrides/hierarchy)."""
    dest = cache_dir / "fabric" / "vanilla" / f"{version_id}-intermediary.jar"
    if dest.exists():
        return dest

    joined = build_joined_vanilla_jar(version_id, cache_dir, tools_dir)
    # Ensures the intermediary tiny file is fetched+cached; path is
    # deterministic from fabric_mappings' own caching convention.
    fabric_mappings.fetch_intermediary_tiny(version_id, cache_dir)
    intermediary_tiny = cache_dir / "fabric" / "tiny" / f"intermediary-{version_id}.tiny"

    dest.parent.mkdir(parents=True, exist_ok=True)
    _run(
        "tiny-remapper",
        [str(joined), str(dest), str(intermediary_tiny), "official", "intermediary"],
        tools_dir,
        f"remapping vanilla jar to intermediary for {version_id}",
    )
    return dest


def remap_fabric_mod_to_named(
    mod_jar_path: Path,
    version_id: str,
    cache_dir: Path = mappings.DEFAULT_CACHE_DIR,
    tools_dir: Path = tools.DEFAULT_TOOLS_DIR,
    output_path: Path | None = None,
) -> RemapReport:
    """Remaps a Fabric mod jar from Intermediary names to Yarn's
    human-readable names *for the given MC version's Yarn mapping*. Returns
    a report with before/after symbol summaries rather than just the output
    path, so callers can see how completely it resolved instead of assuming.

    Important: version_id controls which mapping gets applied, not which
    version the mod jar was originally built for — and those can usefully
    differ. See port_fabric_mod_source() below for why passing the *target*
    porting version here (not the mod's original version) is usually the
    better default when porting, not just inspecting.
    """
    mod_jar_path = Path(mod_jar_path)
    before = summarize_jar_symbols(mod_jar_path)

    vanilla_intermediary = build_intermediary_vanilla_jar(version_id, cache_dir, tools_dir)
    fabric_mappings.fetch_yarn_tiny(version_id, cache_dir)
    build = fabric_mappings.latest_yarn_build(version_id, cache_dir)
    yarn_tiny = cache_dir / "fabric" / "tiny" / f"yarn-{build['version']}.tiny"

    if output_path is None:
        output_path = mod_jar_path.parent / f"{mod_jar_path.stem}-named.jar"

    _run(
        "tiny-remapper",
        [
            str(mod_jar_path),
            str(output_path),
            str(yarn_tiny),
            "intermediary",
            "named",
            str(vanilla_intermediary),
        ],
        tools_dir,
        f"remapping {mod_jar_path.name} to named for {version_id}",
    )

    after = summarize_jar_symbols(output_path)
    return RemapReport(output_jar=output_path, before=before, after=after)


def port_fabric_mod_source(
    mod_jar_path: Path,
    target_version_id: str,
    cache_dir: Path = mappings.DEFAULT_CACHE_DIR,
    tools_dir: Path = tools.DEFAULT_TOOLS_DIR,
    output_path: Path | None = None,
) -> RemapReport:
    """The recommended entrypoint for porting (as opposed to just wanting to
    read a mod's own source): remaps mod_jar_path straight to
    target_version_id's Yarn names, skipping the mod's original version
    entirely.

    Why this beats "decompile with the mod's own version's names, then
    string-rewrite renamed symbols": Fabric's Intermediary IDs are
    *designed* to stay identical across versions for members that persist
    unchanged (validated during development — e.g. `method_7589` stayed
    `method_7589` from 1.15.2 through 1.16.5). A mod's compiled bytecode
    already carries those stable IDs. So remapping directly against the
    target version's Yarn mapping resolves any plain rename (Yarn changing
    what it calls something, e.g. a package move) for free — no rule needed,
    because it was never really a "breaking change" in the mod's own logic,
    just a naming update the mapping data already knows about.

    What it does *not* do for free: anything that's an actual API/behavior
    change (a method's signature changing, a type being swapped out, a
    member being removed) still shows up as a real compile error — which is
    correct, that's real work someone (or the rule-set, eventually) has to
    do. Validated end to end on AppleSkin 1.15.2->1.16.5: dropped a whole
    class of "cannot find symbol" errors (e.g. PacketByteBuf's package
    move) versus remapping to the source version's names first, while
    leaving the genuine breaking changes (blit/fill needing a MatrixStack
    argument now) as real, correctly-surfaced errors.
    """
    return remap_fabric_mod_to_named(
        mod_jar_path, target_version_id, cache_dir, tools_dir, output_path
    )
