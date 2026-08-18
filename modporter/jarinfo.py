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


class NotAModJar(Exception):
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

    @property
    def primary(self) -> ModEntry | None:
        return self.mods[0] if self.mods else None


def _read_zip_text(zf: zipfile.ZipFile, name: str) -> str | None:
    try:
        with zf.open(name) as f:
            return f.read().decode("utf-8")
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
    data = json.loads(text)
    depends = data.get("depends", {})
    mc_range = depends.get("minecraft")
    return [
        ModEntry(
            mod_id=data.get("id", "unknown"),
            version=data.get("version"),
            display_name=data.get("name"),
            minecraft_version_range=mc_range,
        )
    ]


def _parse_quilt_json(text: str) -> list[ModEntry]:
    data = json.loads(text)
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
    if not jar_path.exists():
        raise FileNotFoundError(jar_path)

    with zipfile.ZipFile(jar_path) as zf:
        names = set(zf.namelist())
        class_count = sum(1 for n in names if n.endswith(".class"))

        # Quilt jars often ship a fabric.mod.json shim for compatibility, so
        # check quilt.mod.json first to get the real metadata.
        if "quilt.mod.json" in names:
            text = _read_zip_text(zf, "quilt.mod.json")
            return JarInfo(
                path=jar_path,
                loader="quilt",
                mods=_parse_quilt_json(text),
                class_file_count=class_count,
                metadata_source="quilt.mod.json",
            )

        if "META-INF/neoforge.mods.toml" in names:
            text = _read_zip_text(zf, "META-INF/neoforge.mods.toml")
            return JarInfo(
                path=jar_path,
                loader="neoforge",
                mods=_parse_forge_toml(text),
                class_file_count=class_count,
                metadata_source="META-INF/neoforge.mods.toml",
            )

        if "META-INF/mods.toml" in names:
            text = _read_zip_text(zf, "META-INF/mods.toml")
            return JarInfo(
                path=jar_path,
                loader="forge",
                mods=_parse_forge_toml(text),
                class_file_count=class_count,
                metadata_source="META-INF/mods.toml",
            )

        if "fabric.mod.json" in names:
            text = _read_zip_text(zf, "fabric.mod.json")
            return JarInfo(
                path=jar_path,
                loader="fabric",
                mods=_parse_fabric_json(text),
                class_file_count=class_count,
                metadata_source="fabric.mod.json",
            )

        # Legacy pre-1.13 Forge mods used mcmod.info (JSON array) with no
        # mods.toml. We can still identify them, just without a clean MC
        # version range (that lived in the jar manifest, not mcmod.info).
        if "mcmod.info" in names:
            text = _read_zip_text(zf, "mcmod.info")
            try:
                raw = json.loads(text)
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
            ]
            return JarInfo(
                path=jar_path,
                loader="forge-legacy",
                mods=mods or [ModEntry("unknown", None, None, None)],
                class_file_count=class_count,
                metadata_source="mcmod.info",
            )

    raise NotAModJar(
        f"{jar_path.name}: no mods.toml, neoforge.mods.toml, fabric.mod.json, "
        "quilt.mod.json, or mcmod.info found — not a recognized mod jar "
        "(or it's obfuscated/repackaged in a way this tool doesn't handle yet)."
    )


_SEMVER_RANGE_RE = re.compile(r"[\d]+\.[\d]+(?:\.[\d]+)?")


def guess_source_mc_versions(info: JarInfo) -> list[str]:
    """Best-effort extraction of concrete MC version numbers mentioned in the
    jar's declared version range, e.g. "[1.15,1.16)" -> ["1.15", "1.16"].

    This is informational only — it does not resolve semver ranges against
    the real list of released versions. `mappings.py` does that properly
    once we need an exact version to fetch mappings for.
    """
    entry = info.primary
    if entry is None or not entry.minecraft_version_range:
        return []
    return _SEMVER_RANGE_RE.findall(entry.minecraft_version_range)
