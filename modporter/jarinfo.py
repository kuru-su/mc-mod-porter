"""Inspect a mod .jar and identify loader, mod id/version, and target MC version.

Everything here works offline, straight from the jar's own metadata files:
  - Forge:    META-INF/mods.toml
  - NeoForge: META-INF/neoforge.mods.toml  (same TOML shape as Forge's)
  - Fabric:   fabric.mod.json
  - Quilt:    quilt.mod.json

No network access, no decompiling — this is just "what does the jar say
about itself".
"""

from __future__ import annotations

import json
import re
import tomllib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from modporter import ModPorterError


class NotAModJar(ModPorterError):
    """Raised when the jar has none of the recognized mod-metadata files."""


@dataclass
class ModEntry:
    mod_id: str
    version: str | None
    display_name: str | None
    minecraft_version_range: str | None


@dataclass
class JarInfo:
    path: Path
    loader: str  # "forge" | "neoforge" | "fabric" | "quilt"
    mods: list[ModEntry] = field(default_factory=list)
    class_file_count: int = 0
    metadata_source: str = ""
    filename_version_hint: str | None = None

    @property
    def primary(self) -> ModEntry | None:
        return self.mods[0] if self.mods else None

    @property
    def declared_mc_version(self) -> str | None:
        """The MC version range declared in the mod's own metadata, if any."""
        entry = self.primary
        return entry.minecraft_version_range if entry else None


def _read_zip_text(zf: zipfile.ZipFile, name: str) -> str | None:
    try:
        with zf.open(name) as f:
            return f.read().decode("utf-8-sig")
    except KeyError:
        return None


def _parse_forge_toml(text: str) -> list[ModEntry]:
    data = tomllib.loads(text)
    mods_raw = data.get("mods", [])
    deps = data.get("dependencies", {})

    entries: list[ModEntry] = []
    for m in mods_raw:
        mod_id = m.get("modId", "unknown")
        mc_range = None
        for dep in deps.get(mod_id, []):
            if dep.get("modId") == "minecraft":
                mc_range = dep.get("versionRange")
                break
        entries.append(
            ModEntry(
                mod_id=mod_id,
                version=m.get("version"),
                display_name=m.get("displayName"),
                minecraft_version_range=mc_range,
            )
        )
    return entries


def _parse_fabric_json(text: str) -> list[ModEntry]:
    data = json.loads(text, strict=False)
    depends = data.get("depends", {})
    mc_range = depends.get("minecraft")
    # The fabric.mod.json schema allows a dependency value to be either a
    # single semver-range string (e.g. ">=1.16.2") or a list of acceptable
    # versions/ranges (e.g. Lithium's ["1.16.2", "1.16.3", ...] — an
    # explicit "any of these exact versions" list rather than a range).
    # Normalize to a string either way so callers don't have to care.
    if isinstance(mc_range, list):
        mc_range = " OR ".join(mc_range)
    return [
        ModEntry(
            mod_id=data.get("id", "unknown"),
            version=data.get("version"),
            display_name=data.get("name"),
            minecraft_version_range=mc_range,
        )
    ]


def _parse_quilt_json(text: str) -> list[ModEntry]:
    data = json.loads(text, strict=False)
    ql = data.get("quilt_loader", {})
    mc_range = None
    for dep in ql.get("depends", []):
        # entries can be plain strings ("minecraft") or objects with an "id"
        dep_id = dep if isinstance(dep, str) else dep.get("id")
        if dep_id == "minecraft":
            mc_range = None if isinstance(dep, str) else dep.get("versions")
            break
    meta = ql.get("metadata", {})
    return [
        ModEntry(
            mod_id=ql.get("id", "unknown"),
            version=ql.get("version"),
            display_name=meta.get("name"),
            minecraft_version_range=mc_range,
        )
    ]


def inspect_jar(jar_path: str | Path) -> JarInfo:
    jar_path = Path(jar_path)
    if not jar_path.is_file():
        raise NotAModJar(f"file not found: {jar_path}")
    try:
        return _inspect(jar_path)
    except (zipfile.BadZipFile, ValueError) as e:  # ValueError: broken JSON, TOML or UTF-8
        raise NotAModJar(f"{jar_path.name}: cannot be read as a mod jar ({e})") from e


def _inspect(jar_path: Path) -> JarInfo:
    with zipfile.ZipFile(jar_path) as zf:
        names = set(zf.namelist())
        class_count = sum(1 for n in names if n.endswith(".class"))
        filename_hint = guess_version_from_filename(jar_path.name)

        # Quilt jars often ship a fabric.mod.json shim for compatibility, so
        # check quilt.mod.json first to get the real metadata.
        if "quilt.mod.json" in names:
            text = _read_zip_text(zf, "quilt.mod.json")
            loader, mods, source = "quilt", _parse_quilt_json(text), "quilt.mod.json"

        elif "META-INF/neoforge.mods.toml" in names:
            text = _read_zip_text(zf, "META-INF/neoforge.mods.toml")
            loader, mods, source = (
                "neoforge",
                _parse_forge_toml(text),
                "META-INF/neoforge.mods.toml",
            )

        elif "META-INF/mods.toml" in names:
            text = _read_zip_text(zf, "META-INF/mods.toml")
            loader, mods, source = "forge", _parse_forge_toml(text), "META-INF/mods.toml"

        elif "fabric.mod.json" in names:
            text = _read_zip_text(zf, "fabric.mod.json")
            loader, mods, source = "fabric", _parse_fabric_json(text), "fabric.mod.json"

        # Legacy pre-1.13 Forge mods used mcmod.info (JSON array) with no
        # mods.toml. We can still identify them, just without a clean MC
        # version range (that lived in the jar manifest, not mcmod.info).
        elif "mcmod.info" in names:
            text = _read_zip_text(zf, "mcmod.info")
            try:
                raw = json.loads(text, strict=False)
                entries_raw = raw if isinstance(raw, list) else raw.get("modList", [])
            except (json.JSONDecodeError, AttributeError):
                entries_raw = []
            mods = [
                ModEntry(
                    mod_id=e.get("modid", "unknown"),
                    version=e.get("version"),
                    display_name=e.get("name"),
                    minecraft_version_range=e.get("mcversion"),
                )
                for e in entries_raw
            ] or [ModEntry("unknown", None, None, None)]
            loader, source = "forge-legacy", "mcmod.info"

        else:
            raise NotAModJar(
                f"{jar_path.name}: no mods.toml, neoforge.mods.toml, fabric.mod.json, "
                "quilt.mod.json, or mcmod.info found: not a recognized mod jar "
                "(or it is packaged in a way this tool does not handle)."
            )

        return JarInfo(
            path=jar_path,
            loader=loader,
            mods=mods,
            class_file_count=class_count,
            metadata_source=source,
            filename_version_hint=filename_hint,
        )


# Matches plausible Minecraft version numbers (1.7 through 1.21.x, and the
# year-based ones from 26.1), guarding
# against matching a fragment of the *mod's own* semver (e.g. the "1.0" in
# "appleskin-1.0.14") by requiring the minor component to be a real MC
# release line and not be glued to other digits.
_MC_VERSION_RE = re.compile(
    r"(?<![0-9.])(?:1\.(?:7|8|9|1[0-9]|2[0-1])|2[6-9]\.[1-9])(?:\.\d{1,2})?(?![0-9])"
)
_MC_VERSION_WITH_MC_PREFIX_RE = re.compile(
    r"mc[-_]?((?:1\.(?:7|8|9|1[0-9]|2[0-1])|2[6-9]\.[1-9])(?:\.\d{1,2})?)", re.IGNORECASE
)

_SEMVER_RANGE_RE = re.compile(r"[\d]+\.[\d]+(?:\.[\d]+)?")


def guess_version_from_filename(filename: str) -> str | None:
    """Best-effort guess at the target MC version from a filename, using the
    "mc1.15.2"-style convention common on Modrinth/CurseForge. This is a
    fallback for the (common) case where the mod's own metadata doesn't
    declare a minecraft dependency at all — see AppleSkin for an example.
    """
    m = _MC_VERSION_WITH_MC_PREFIX_RE.search(filename)
    if m:
        return m.group(1)
    m = _MC_VERSION_RE.search(filename)
    return m.group(0) if m else None


def guess_source_mc_versions(info: JarInfo) -> list[str]:
    """Best-effort extraction of concrete MC version numbers mentioned in the
    jar's declared version range, e.g. "[1.15,1.16)" -> ["1.15", "1.16"].

    This is informational only — it does not resolve semver ranges against
    the real list of released versions.
    """
    entry = info.primary
    if entry is None or not entry.minecraft_version_range:
        return []
    return _SEMVER_RANGE_RE.findall(entry.minecraft_version_range)
