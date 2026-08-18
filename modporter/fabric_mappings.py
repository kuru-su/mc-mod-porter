"""Fetch and parse Fabric's mapping data: Intermediary (obfuscated <-> stable
per-version identifier) and Yarn (intermediary <-> human-readable).

Both are published officially by FabricMC:
  - Version listings: meta.fabricmc.net (JSON API)
  - Actual mapping jars: maven.fabricmc.net

Unlike Forge (see modporter/mappings.py + modporter/README notes on SRG),
Fabric mods are reobfuscated for distribution to *Intermediary* names, and
Yarn mapping files are published directly as intermediary<->named — no
separate merge/chain step is needed to get from a mod jar's real symbols to
human-readable ones. This was verified against a real mod (AppleSkin) — see
work/ scratch scripts from that session for the validation trace.

Caveat found during that validation: mods using Mixin (very common in the
Fabric ecosystem) declare @Shadow fields/methods whose *names themselves*
are the target-resolution mechanism (matched against a "refmap" JSON at mod
load time). A generic bytecode remapper correctly leaves these names alone,
which means a small number of symbols in a Mixin-heavy mod won't come out
"named" the way ordinary method/field references do. That's expected
behavior, not a parsing bug — see modporter/remap.py notes once that's
wired up.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from modporter.mappings import DEFAULT_CACHE_DIR, MappingUnavailable
from modporter.net import fetch_bytes, fetch_json

META_BASE = "https://meta.fabricmc.net/v2/versions"
MAVEN_BASE = "https://maven.fabricmc.net"


def has_intermediary(version_id: str, cache_dir: Path = DEFAULT_CACHE_DIR) -> bool:
    data = fetch_json(
        f"{META_BASE}/intermediary/{version_id}",
        cache_dir / "fabric" / f"intermediary-{version_id}.json",
    )
    return bool(data)


def latest_yarn_build(version_id: str, cache_dir: Path = DEFAULT_CACHE_DIR) -> dict:
    """Returns the metadata dict for the highest-numbered Yarn build for a
    given MC version, e.g. {'gameVersion': '1.15.2', 'build': 17, 'maven':
    'net.fabricmc:yarn:1.15.2+build.17', 'version': '1.15.2+build.17', ...}
    """
    data = fetch_json(
        f"{META_BASE}/yarn/{version_id}", cache_dir / "fabric" / f"yarn-{version_id}.json"
    )
    if not data:
        raise MappingUnavailable(
            f"No Yarn mappings published for Minecraft {version_id}. Check the "
            "version string (e.g. '1.16.5' not 'v1.16.5'), or this version may "
            "predate/postdate Fabric's mapping coverage."
        )
    return max(data, key=lambda b: b["build"])


def _download_tiny_from_maven_jar(
    maven_coord: str, artifact_id: str, cache_dir: Path, *, classifier: str = "v2"
) -> str:
    """maven_coord like 'net.fabricmc:yarn:1.15.2+build.17' -> fetches the
    '-v2.jar' classifier (Tiny v2, merged intermediary+named) and returns the
    text of mappings/mappings.tiny inside it."""
    group, artifact, version = maven_coord.split(":")
    group_path = group.replace(".", "/")
    jar_name = f"{artifact}-{version}-{classifier}.jar"
    url = f"{MAVEN_BASE}/{group_path}/{artifact}/{version}/{jar_name}"
    cache_path = cache_dir / "fabric" / "jars" / jar_name
    fetch_bytes(url, cache_path)

    tiny_cache = cache_dir / "fabric" / "tiny" / f"{artifact}-{version}.tiny"
    if tiny_cache.exists():
        return tiny_cache.read_text(encoding="utf-8")
    with zipfile.ZipFile(cache_path) as zf:
        text = zf.read("mappings/mappings.tiny").decode("utf-8")
    tiny_cache.parent.mkdir(parents=True, exist_ok=True)
    tiny_cache.write_text(text, encoding="utf-8")
    return text


def fetch_intermediary_tiny(version_id: str, cache_dir: Path = DEFAULT_CACHE_DIR) -> str:
    """Returns the raw Tiny v2 text for official<->intermediary, for the
    *merged* (client+server) jar namespace Fabric's tooling uses."""
    if not has_intermediary(version_id, cache_dir):
        raise MappingUnavailable(f"No Intermediary mappings published for {version_id}.")
    return _download_tiny_from_maven_jar(
        f"net.fabricmc:intermediary:{version_id}", "intermediary", cache_dir
    )


def fetch_yarn_tiny(version_id: str, cache_dir: Path = DEFAULT_CACHE_DIR) -> str:
    """Returns the raw Tiny v2 text for intermediary<->named (human-readable)
    using the latest published Yarn build for this MC version."""
    build = latest_yarn_build(version_id, cache_dir)
    return _download_tiny_from_maven_jar(build["maven"], "yarn", cache_dir)


# --- Tiny v2 parser ----------------------------------------------------------
#
# Format (see FabricMC/mapping-io for the authoritative spec):
#
#   tiny  2  0  <namespace-a>  <namespace-b>  [...more namespaces]
#   c  <a-class-name>  <b-class-name>  [...]
#       m  <descriptor>  <a-method-name>  <b-method-name>  [...]
#           p  <index>  <a-param-name>  <b-param-name>  [...]
#       f  <descriptor>  <a-field-name>  <b-field-name>  [...]
#
# Indentation is meaningful (tabs): class lines at depth 0, method/field
# lines at depth 1 (nested under the preceding class), param lines at depth 2
# (nested under the preceding method). Comments can appear at any depth.
# We parse generically over however many namespaces the header declares,
# since not every Tiny file is exactly 2 columns.


@dataclass
class TinyMethod:
    owner_names: dict[str, str]  # namespace -> owning class name
    descriptor: str
    names: dict[str, str]  # namespace -> member name


@dataclass
class TinyField:
    owner_names: dict[str, str]
    descriptor: str
    names: dict[str, str]


@dataclass
class TinyMappingSet:
    namespaces: list[str]
    classes: list[dict[str, str]] = field(default_factory=list)
    methods: list[TinyMethod] = field(default_factory=list)
    fields: list[TinyField] = field(default_factory=list)

    def class_index(self, namespace: str) -> dict[str, dict[str, str]]:
        """Lookup table: name-in-`namespace` -> full per-namespace name dict."""
        return {c[namespace]: c for c in self.classes if namespace in c}

    def find_method(self, namespace: str, name: str) -> list[TinyMethod]:
        return [m for m in self.methods if m.names.get(namespace) == name]

    def find_field(self, namespace: str, name: str) -> list[TinyField]:
        return [f for f in self.fields if f.names.get(namespace) == name]


def _indent_depth(line: str) -> int:
    depth = 0
    while depth < len(line) and line[depth] == "\t":
        depth += 1
    return depth


def parse_tiny_v2(text: str) -> TinyMappingSet:
    lines = text.splitlines()
    if not lines or not lines[0].startswith("tiny\t2\t"):
        raise ValueError("not a recognized Tiny v2 file (missing 'tiny\\t2\\t...' header)")

    namespaces = lines[0].split("\t")[3:]
    result = TinyMappingSet(namespaces=namespaces)

    current_class: dict[str, str] | None = None
    current_method: TinyMethod | None = None

    for raw_line in lines[1:]:
        if not raw_line.strip():
            continue
        depth = _indent_depth(raw_line)
        parts = raw_line[depth:].split("\t")
        kind = parts[0]

        if kind == "c" and depth == 0:
            current_class = dict(zip(namespaces, parts[1:]))
            result.classes.append(current_class)
            current_method = None

        elif kind == "m" and depth == 1 and current_class is not None:
            descriptor = parts[1]
            names = dict(zip(namespaces, parts[2:]))
            current_method = TinyMethod(
                owner_names=current_class, descriptor=descriptor, names=names
            )
            result.methods.append(current_method)

        elif kind == "f" and depth == 1 and current_class is not None:
            descriptor = parts[1]
            names = dict(zip(namespaces, parts[2:]))
            result.fields.append(TinyField(owner_names=current_class, descriptor=descriptor, names=names))
            current_method = None

        elif kind == "p" and depth == 2:
            continue  # parameter names — not needed yet, skip rather than mis-parse

        elif kind == "c" and depth == 1:
            continue  # per-line javadoc/comment child node — not needed yet

        # Anything else (unrecognized depth/kind combos) is tolerated and
        # skipped rather than raising, so a future Tiny v2 addition doesn't
        # hard-break parsing of the parts we do understand.

    return result


def get_intermediary_mapping(
    version_id: str, cache_dir: Path = DEFAULT_CACHE_DIR
) -> TinyMappingSet:
    return parse_tiny_v2(fetch_intermediary_tiny(version_id, cache_dir))


def get_yarn_mapping(version_id: str, cache_dir: Path = DEFAULT_CACHE_DIR) -> TinyMappingSet:
    return parse_tiny_v2(fetch_yarn_tiny(version_id, cache_dir))


# --- Access widener remapping -----------------------------------------------
#
# Found while porting a mod (Lithium) that reaches deep into vanilla
# internals: a published mod jar's accesswidener file is namespaced
# "intermediary" (that's Loom's own build-time output format), but Loom's
# `accessWidenerPath` build.gradle setting expects a "named"-namespace
# *source* file and remaps it to intermediary itself when building — see
# https://wiki.fabricmc.net/tutorial:accesswidening. Pointing Loom at an
# already-intermediary file fails with "Namespace mismatch, expected named
# got intermediary" — a real error hit during development, not a guess.
#
# So: to reuse a mod's own accesswidener when porting, we have to translate
# it from intermediary back to the target version's named identifiers
# ourselves, the same way we do for the jar's actual bytecode.

_DESCRIPTOR_CLASS_REF_RE = re.compile(r"L([^;]+);")


def _remap_descriptor_class_refs(descriptor: str, class_map: dict[str, str]) -> str:
    return _DESCRIPTOR_CLASS_REF_RE.sub(
        lambda m: f"L{class_map.get(m.group(1), m.group(1))};", descriptor
    )


class AccessWidenerFormatError(ValueError):
    """Raised when the input doesn't look like a v1/v2 access widener file."""


def remap_access_widener(
    text: str, mapping: TinyMappingSet, to_namespace: str = "named"
) -> str:
    """Translates an access widener's entries from whatever namespace its
    header declares (normally "intermediary" for one pulled out of a
    published jar) into to_namespace, using mapping (get a target version's
    Yarn mapping via get_yarn_mapping() for the normal porting case).

    Entries whose symbol can't be found in the target mapping (a genuinely
    removed/renamed member, not just a stable rename) are left with their
    original identifier rather than dropped — that will show up as a
    correctly-reported "cannot find symbol" compile error later, same as
    everywhere else in this pipeline, rather than silently vanishing."""
    lines = text.splitlines()
    if not lines:
        raise AccessWidenerFormatError("empty file")

    header = lines[0].split("\t")
    if len(header) < 3 or header[0] != "accessWidener":
        raise AccessWidenerFormatError(
            "missing 'accessWidener\\t<version>\\t<namespace>' header line"
        )
    from_namespace = header[2]

    if from_namespace not in mapping.namespaces or to_namespace not in mapping.namespaces:
        raise AccessWidenerFormatError(
            f"mapping has namespaces {mapping.namespaces}, but file needs "
            f"'{from_namespace}' -> '{to_namespace}'"
        )

    if from_namespace == to_namespace:
        return text

    class_map = {
        c[from_namespace]: c[to_namespace]
        for c in mapping.classes
        if from_namespace in c and to_namespace in c
    }

    out_lines = [f"accessWidener\t{header[1]}\t{to_namespace}"]
    for line in lines[1:]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            out_lines.append(line)
            continue

        parts = line.split("\t")
        if len(parts) < 3:
            out_lines.append(line)  # tolerate anything we don't recognize
            continue

        access, member_kind, owner = parts[0], parts[1], parts[2]
        new_owner = class_map.get(owner, owner)

        if member_kind == "class" or len(parts) < 5:
            out_lines.append("\t".join([access, member_kind, new_owner, *parts[3:]]))
            continue

        name, descriptor = parts[3], parts[4]
        candidates = (
            mapping.find_method(from_namespace, name)
            if member_kind == "method"
            else mapping.find_field(from_namespace, name)
        )
        match = next(
            (
                m
                for m in candidates
                if m.owner_names.get(from_namespace) == owner and m.descriptor == descriptor
            ),
            None,
        )
        new_name = match.names.get(to_namespace, name) if match else name
        new_descriptor = _remap_descriptor_class_refs(descriptor, class_map)
        out_lines.append("\t".join([access, member_kind, new_owner, new_name, new_descriptor]))

    return "\n".join(out_lines) + "\n"
