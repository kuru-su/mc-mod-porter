"""Fetch and parse Fabric's mapping data: Intermediary (obfuscated <-> stable
identifier) and Yarn (intermediary <-> human-readable).

Both are published officially by FabricMC:
  - Version listings: meta.fabricmc.net (JSON API)
  - Actual mapping jars: maven.fabricmc.net

Fabric mods for Minecraft up to 1.21.11 are distributed with Intermediary
names, which stay the same between versions for members that persist. So a
mod is ported by naming its Intermediary symbols with the *target* version's
mapping: plain renames resolve for free.

Minecraft 26.1+ has no Yarn and no Intermediary: it ships with Mojang's real
names. For those targets we name Intermediary symbols with Mojang's names
from the last obfuscated version instead (mojang_named_tiny).
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from modporter import mappings
from modporter.mappings import DEFAULT_CACHE_DIR, MappingUnavailable
from modporter.net import LISTING_MAX_AGE, fetch_bytes, fetch_json, write_atomic

META_BASE = "https://meta.fabricmc.net/v2/versions"
MAVEN_BASE = "https://maven.fabricmc.net"

LAST_OBFUSCATED_VERSION = "1.21.11"

def has_intermediary(version_id: str, cache_dir: Path = DEFAULT_CACHE_DIR) -> bool:
    data = fetch_json(
        f"{META_BASE}/intermediary/{version_id}",
        cache_dir / "fabric" / f"intermediary-{version_id}.json",
        max_age=LISTING_MAX_AGE,
    )
    return bool(data)


def latest_yarn_build(version_id: str, cache_dir: Path = DEFAULT_CACHE_DIR) -> dict:
    """Returns the metadata dict for the highest-numbered Yarn build for a
    given MC version, e.g. {'gameVersion': '1.15.2', 'build': 17, 'maven':
    'net.fabricmc:yarn:1.15.2+build.17', 'version': '1.15.2+build.17', ...}
    """
    data = fetch_json(
        f"{META_BASE}/yarn/{version_id}",
        cache_dir / "fabric" / f"yarn-{version_id}.json",
        max_age=LISTING_MAX_AGE,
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
    write_atomic(tiny_cache, text.encode("utf-8"))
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


# --- Mapping selection -------------------------------------------------------


def mapping_version(target_version_id: str) -> str:
    """The obfuscated version whose mappings name a mod for this target."""
    if mappings.is_unobfuscated(target_version_id):
        return LAST_OBFUSCATED_VERSION
    return target_version_id


def named_tiny_path(target_version_id: str, cache_dir: Path = DEFAULT_CACHE_DIR) -> Path:
    """Path of the intermediary -> named Tiny file to use for this target."""
    if mappings.is_unobfuscated(target_version_id):
        return mojang_named_tiny(LAST_OBFUSCATED_VERSION, cache_dir)
    fetch_yarn_tiny(target_version_id, cache_dir)
    build = latest_yarn_build(target_version_id, cache_dir)
    return cache_dir / "fabric" / "tiny" / f"yarn-{build['version']}.tiny"


_DESCRIPTOR_CLASS_REF_RE = re.compile(r"L([^;]+);")
_PRIMITIVES = {
    "void": "V", "boolean": "Z", "byte": "B", "char": "C", "short": "S",
    "int": "I", "long": "J", "float": "F", "double": "D",
}  # fmt: skip


def _java_type_to_descriptor(java_type: str, class_map: dict[str, str]) -> str:
    base = java_type.rstrip("[]")
    dimensions = (len(java_type) - len(base)) // 2
    descriptor = _PRIMITIVES.get(base) or f"L{class_map.get(base, base).replace('.', '/')};"
    return "[" * dimensions + descriptor


def join_mojang_names(
    intermediary: TinyMappingSet, mojang_sides: list[mappings.MappingSet]
) -> str:
    """Joins obfuscated->intermediary with Mojang's obfuscated->official names
    into Tiny v2 text mapping intermediary -> named. Symbols without a Mojang
    name keep their intermediary one."""
    class_names: dict[str, str] = {}
    member_names: dict[tuple[str, str, str], str] = {}
    for side in mojang_sides:
        for obf, official in side.class_obf_to_official.items():
            class_names[obf.replace(".", "/")] = official.replace(".", "/")
        for m in side.members:
            descriptor = _java_type_to_descriptor(
                m.return_or_field_type, side.class_official_to_obf
            )
            if m.is_method:
                params = "".join(
                    _java_type_to_descriptor(p, side.class_official_to_obf)
                    for p in m.params.split(",")
                    if p
                )
                descriptor = f"({params}){descriptor}"
            key = (m.obf_class.replace(".", "/"), m.obf_name, descriptor)
            member_names[key] = m.official_name

    to_intermediary = {c["official"]: c["intermediary"] for c in intermediary.classes}

    def member_lines(kind: str, members: list) -> dict[str, list[str]]:
        by_owner: dict[str, list[str]] = {}
        for m in members:
            owner, obf_name = m.owner_names["official"], m.names["official"]
            name = member_names.get((owner, obf_name, m.descriptor), m.names["intermediary"])
            descriptor = _DESCRIPTOR_CLASS_REF_RE.sub(
                lambda ref: f"L{to_intermediary.get(ref.group(1), ref.group(1))};", m.descriptor
            )
            by_owner.setdefault(owner, []).append(
                f"\t{kind}\t{descriptor}\t{m.names['intermediary']}\t{name}"
            )
        return by_owner

    methods = member_lines("m", intermediary.methods)
    fields = member_lines("f", intermediary.fields)
    lines = ["tiny\t2\t0\tintermediary\tnamed"]
    for c in intermediary.classes:
        obf = c["official"]
        lines.append(f"c\t{c['intermediary']}\t{class_names.get(obf, c['intermediary'])}")
        lines += methods.get(obf, []) + fields.get(obf, [])
    return "\n".join(lines) + "\n"


def mojang_named_tiny(version_id: str, cache_dir: Path = DEFAULT_CACHE_DIR) -> Path:
    dest = cache_dir / "fabric" / "tiny" / f"mojang-{version_id}.tiny"
    if not dest.exists():
        text = join_mojang_names(
            parse_tiny_v2(fetch_intermediary_tiny(version_id, cache_dir)),
            [mappings.get_mapping_set(version_id, side, cache_dir) for side in ("client", "server")],
        )
        write_atomic(dest, text.encode("utf-8"))
    return dest


# --- Translating names in text -----------------------------------------------


class NameTranslator:
    """Replaces Intermediary names inside text (decompiled source, Mixin
    strings, access wideners) with the target's readable names.

    Safe as plain token replacement because Intermediary numbers are globally
    unique. Names the target doesn't have are left alone: they are members
    that version removed or replaced, and need a human."""

    _CLASS_RE = re.compile(r"net([/.])minecraft\1class_\d+(?:\$\w+)*")
    _MEMBER_RE = re.compile(r"\b(?:method|field|comp)_\d+\b")
    _LEFTOVER_RE = re.compile(r"\b(?:class|method|field|comp)_\d+\b")

    def __init__(self, mapping: TinyMappingSet, existing: TinyMappingSet | None = None):
        """existing: the target's Intermediary listing. Yarn hasn't named every
        member; an unnamed one keeps its Intermediary name and is not missing."""
        self._classes = {c["intermediary"]: c["named"] for c in mapping.classes}
        self._members = {
            m.names["intermediary"]: m.names["named"]
            for m in (*mapping.methods, *mapping.fields)
            if m.names.get("named")
        }
        self._existing = set()
        if existing:
            self._existing = {c["intermediary"].split("/")[-1] for c in existing.classes}
            self._existing |= {
                m.names["intermediary"] for m in (*existing.methods, *existing.fields)
            }

    @classmethod
    def for_target(
        cls, target_version_id: str, cache_dir: Path = DEFAULT_CACHE_DIR
    ) -> NameTranslator:
        path = named_tiny_path(target_version_id, cache_dir)
        existing = None
        if not mappings.is_unobfuscated(target_version_id):
            existing = parse_tiny_v2(fetch_intermediary_tiny(target_version_id, cache_dir))
        return cls(parse_tiny_v2(path.read_text(encoding="utf-8")), existing)

    def missing(self, text: str) -> list[str]:
        """Intermediary names left in translated text that the target lacks."""
        found = dict.fromkeys(self._LEFTOVER_RE.findall(text))
        return [name for name in found if name not in self._existing]

    def _class_name(self, match: re.Match) -> str:
        separator = match.group(1)
        name = match.group(0).replace(".", "/")
        outer, nested = name, ""
        while outer not in self._classes and "$" in outer:
            outer, _, last = outer.rpartition("$")
            nested = f"${last}{nested}"
        return (self._classes.get(outer, outer) + nested).replace("/", separator)

    def members(self, text: str) -> str:
        return self._MEMBER_RE.sub(lambda m: self._members.get(m.group(0), m.group(0)), text)

    def translate(self, text: str) -> str:
        return self.members(self._CLASS_RE.sub(self._class_name, text))


class AccessWidenerFormatError(MappingUnavailable):
    """Raised when the input doesn't look like an access widener file."""


def remap_access_widener(text: str, translator: NameTranslator, namespace: str) -> str:
    """Published jars carry their access widener (or class tweaker) in the
    intermediary namespace, but Loom wants the source form: "named" when it
    remaps, "official" for 26.1+."""
    header, _, body = text.partition("\n")
    parts = header.split()
    if len(parts) != 3 or parts[0] not in ("accessWidener", "classTweaker"):
        raise AccessWidenerFormatError(
            "access widener has no '<accessWidener|classTweaker> <version> <namespace>' header"
        )
    if parts[2] != "intermediary":
        return text
    return f"{parts[0]}\t{parts[1]}\t{namespace}\n{translator.translate(body)}"
