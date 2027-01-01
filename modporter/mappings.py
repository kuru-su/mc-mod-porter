"""Fetch and parse Mojang's official (obfuscated <-> human-readable) mappings.

Source: Mojang's public piston-meta endpoints (the same ones the vanilla
launcher uses) — no auth, no scraping, just the documented version manifest
and per-version JSON that list a `client_mappings`/`server_mappings` URL
when one exists for that version (roughly 1.14.4 onward).

These give a Fabric mod Mojang's real names, which is what Minecraft 26.1+
uses directly: see fabric_mappings.mojang_named_tiny().

Everything downloaded here is cached under cache/ so repeated runs (and
repeated version lookups across a porting job) don't re-hit the network.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from modporter import ModPorterError
from modporter.net import HOME_DIR, LISTING_MAX_AGE, fetch_bytes, fetch_text

MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"

DEFAULT_CACHE_DIR = HOME_DIR / "cache"


def version_key(version_id: str) -> tuple[int, ...]:
    """'1.20.5' -> (1, 20, 5), '26.1' -> (26, 1): comparable release numbers."""
    if not re.fullmatch(r"\d+(\.\d+)+", version_id):
        raise MappingUnavailable(
            f"'{version_id}' is not a release version number. Use e.g. '1.16.5' or "
            "'26.1'; snapshots and pre-releases are not supported."
        )
    return tuple(int(part) for part in version_id.split("."))


def is_unobfuscated(version_id: str) -> bool:
    """Since 26.1 Minecraft ships with its real names, so there is no Yarn,
    no Intermediary, and nothing to remap when building."""
    return version_key(version_id) >= (26,)


class MappingUnavailable(ModPorterError):
    """Raised when a version has no published Mojang mappings (pre-1.14.4),
    or the requested side (client/server) isn't published for it."""


def get_version_manifest(cache_dir: Path = DEFAULT_CACHE_DIR, *, force: bool = False) -> dict:
    text = fetch_text(MANIFEST_URL, cache_dir / "version_manifest_v2.json", force=force, max_age=LISTING_MAX_AGE)
    return json.loads(text)


def find_version_entry(manifest: dict, version_id: str) -> dict | None:
    for entry in manifest.get("versions", []):
        if entry["id"] == version_id:
            return entry
    return None


def get_version_meta(
    version_id: str, cache_dir: Path = DEFAULT_CACHE_DIR, *, force: bool = False
) -> dict:
    manifest = get_version_manifest(cache_dir, force=force)
    entry = find_version_entry(manifest, version_id)
    if entry is None:
        raise MappingUnavailable(
            f"'{version_id}' is not a known Minecraft version (checked Mojang's "
            "version manifest). Check spelling: '1.16.5', not 'v1.16.5'."
        )
    text = fetch_text(entry["url"], cache_dir / "versions" / f"{version_id}.json", force=force)
    return json.loads(text)


def required_java_version(version_id: str, cache_dir: Path = DEFAULT_CACHE_DIR) -> int:
    """The Java major version Mojang runs this release on (8, 16, 17, 21, 25)."""
    return get_version_meta(version_id, cache_dir).get("javaVersion", {}).get("majorVersion", 8)


def get_mapping_url(version_id: str, side: str, cache_dir: Path = DEFAULT_CACHE_DIR) -> str:
    assert side in ("client", "server")
    meta = get_version_meta(version_id, cache_dir)
    key = f"{side}_mappings"
    downloads = meta.get("downloads", {})
    if key not in downloads:
        raise MappingUnavailable(
            f"Minecraft {version_id} has no published {side} mappings from Mojang "
            "(official mappings only go back to ~1.14.4). Older versions need the "
            "MCP mapping archive instead — not yet supported by this tool."
        )
    return downloads[key]["url"]


def fetch_official_mappings_text(
    version_id: str, side: str = "client", cache_dir: Path = DEFAULT_CACHE_DIR
) -> str:
    url = get_mapping_url(version_id, side, cache_dir)
    dest = cache_dir / "mappings" / f"{version_id}-{side}.txt"
    return fetch_text(url, dest)


def fetch_vanilla_jar(
    version_id: str, side: str, cache_dir: Path = DEFAULT_CACHE_DIR
) -> Path:
    """Downloads (if needed) the real vanilla client.jar or server.jar for a
    version, straight from Mojang's CDN. Used as a classpath/library
    reference when remapping mod jars (both loaders' pipelines need this —
    see modporter/remap.py) and, merged together, as the basis for building
    a version's "joined" jar."""
    assert side in ("client", "server")
    meta = get_version_meta(version_id, cache_dir)
    download = meta.get("downloads", {}).get(side)
    if download is None:
        raise MappingUnavailable(f"Minecraft {version_id} has no published {side} jar.")
    dest = cache_dir / "vanilla" / f"{version_id}-{side}.jar"
    fetch_bytes(download["url"], dest, checksum=download.get("sha1"))
    return dest


# --- Proguard-format mapping parser -----------------------------------------
#
# Mojang publishes these as standard Proguard mapping files:
#
#   net.minecraft.client.Minecraft -> aey:
#       4:4:void <init>(net.minecraft.client.main.GameConfig) -> <init>
#       23:23:int getFrameCount() -> b
#       int field -> a
#
# i.e. `official -> obfuscated` at both the class and member level, with
# methods optionally prefixed by a source line range.

_CLASS_LINE_RE = re.compile(r"^(?P<official>\S+) -> (?P<obf>\S+):$")
_MEMBER_LINE_RE = re.compile(
    r"^(?:\d+:\d+:)?(?P<type>[\w.\[\]$]+(?:<.*?>)?)\s+"
    r"(?P<name>[\w<>$]+)(?:\((?P<params>[^)]*)\))? -> (?P<obf>\S+)$"
)


@dataclass
class MemberMapping:
    is_method: bool
    official_class: str
    obf_class: str
    return_or_field_type: str
    official_name: str
    params: str | None  # comma-separated official-name param types; None for fields
    obf_name: str


@dataclass
class MappingSet:
    version_id: str
    side: str
    class_official_to_obf: dict[str, str] = field(default_factory=dict)
    class_obf_to_official: dict[str, str] = field(default_factory=dict)
    members: list[MemberMapping] = field(default_factory=list)

    def obf_class_for(self, official_class: str) -> str | None:
        return self.class_official_to_obf.get(official_class)

    def official_class_for(self, obf_class: str) -> str | None:
        return self.class_obf_to_official.get(obf_class)


def parse_official_mappings(text: str, version_id: str, side: str) -> MappingSet:
    mapping = MappingSet(version_id=version_id, side=side)
    current_official_class: str | None = None
    current_obf_class: str | None = None

    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.startswith("#"):
            continue

        if not raw_line.startswith(" "):
            m = _CLASS_LINE_RE.match(raw_line)
            if not m:
                continue  # tolerate unexpected header lines rather than hard-fail
            current_official_class = m.group("official")
            current_obf_class = m.group("obf")
            mapping.class_official_to_obf[current_official_class] = current_obf_class
            mapping.class_obf_to_official[current_obf_class] = current_official_class
            continue

        if current_official_class is None:
            continue  # member line before any class header — malformed input

        m = _MEMBER_LINE_RE.match(raw_line.strip())
        if not m:
            continue
        is_method = m.group("params") is not None
        mapping.members.append(
            MemberMapping(
                is_method=is_method,
                official_class=current_official_class,
                obf_class=current_obf_class,
                return_or_field_type=m.group("type"),
                official_name=m.group("name"),
                params=m.group("params") if is_method else None,
                obf_name=m.group("obf"),
            )
        )

    return mapping


def get_mapping_set(
    version_id: str, side: str = "client", cache_dir: Path = DEFAULT_CACHE_DIR
) -> MappingSet:
    text = fetch_official_mappings_text(version_id, side, cache_dir)
    return parse_official_mappings(text, version_id, side)
