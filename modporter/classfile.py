"""Minimal JVM classfile constant-pool reader.

This is deliberately *not* a decompiler or even a full classfile parser —
it just walks the constant pool structure enough to pull out every UTF8
constant (which covers every method/field/class name and descriptor a
class references), so we can cheaply check "what naming scheme does this
bytecode use" without needing javap or a real decompiler. That's exactly
what it was built for and validated against during this project's
Forge/Fabric mapping investigation: before/after symbol counts on a real
mod jar, several times over, with sane, non-crashing results.

See JVM spec section 4.4 for the constant pool tag values and the historically
awkward "Long/Double take two constant pool slots" rule this has to
respect to stay in sync with `constant_pool_count`.
"""

from __future__ import annotations

import re
import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

# Tag -> extra byte length to skip *after* the 1-byte tag, for constant kinds
# we don't need the content of. Utf8 (1) and the two-slot Long/Double (5, 6)
# are handled specially below, so they're not in this table.
_FIXED_LENGTH_TAGS = {
    7: 2,  # Class
    8: 2,  # String
    16: 2,  # MethodType
    19: 2,  # Module
    20: 2,  # Package
    15: 3,  # MethodHandle
    3: 4,  # Integer
    4: 4,  # Float
    9: 4,  # Fieldref
    10: 4,  # Methodref
    11: 4,  # InterfaceMethodref
    12: 4,  # NameAndType
    17: 4,  # Dynamic
    18: 4,  # InvokeDynamic
}
_LONG_OR_DOUBLE_TAGS = {5, 6}
_UTF8_TAG = 1


def read_utf8_constants(class_bytes: bytes) -> list[str]:
    """Returns every UTF8 constant-pool entry in a .class file's bytes, in
    constant-pool order. Raises ValueError on a tag byte it doesn't
    recognize, rather than silently misreading the rest of the pool."""
    off = 8  # magic(4) + minor_version(2) + major_version(2)
    cp_count = struct.unpack_from(">H", class_bytes, off)[0]
    off += 2

    utf8s: list[str] = []
    i = 1
    while i < cp_count:
        tag = class_bytes[off]
        off += 1

        if tag == _UTF8_TAG:
            length = struct.unpack_from(">H", class_bytes, off)[0]
            off += 2
            utf8s.append(class_bytes[off : off + length].decode("utf-8", "replace"))
            off += length
        elif tag in _LONG_OR_DOUBLE_TAGS:
            off += 8
            i += 1  # Long/Double occupy two constant-pool indices (JVM spec section 4.4.5)
        elif tag in _FIXED_LENGTH_TAGS:
            off += _FIXED_LENGTH_TAGS[tag]
        else:
            raise ValueError(f"unknown constant pool tag {tag} at byte offset {off - 1}")

        i += 1

    return utf8s


# Heuristics for "what naming scheme is this": not exhaustive, just enough
# to answer the question that mattered during development — is this jar's
# bytecode SRG-named (Forge), Intermediary-named (Fabric), or something
# else (already human-readable / obfuscated).
_SRG_METHOD_RE = re.compile(r"^func_\d+_[A-Za-z]+_?$")
_SRG_FIELD_RE = re.compile(r"^field_\d+_[A-Za-z]+_?$")
_INTERMEDIARY_METHOD_RE = re.compile(r"^method_\d+$")
_INTERMEDIARY_FIELD_RE = re.compile(r"^field_\d+$")
_INTERMEDIARY_CLASS_RE = re.compile(r"(^|/)class_\d+(\$|$)")


@dataclass
class JarSymbolSummary:
    class_file_count: int
    srg_symbols: set[str] = field(default_factory=set)
    intermediary_method_symbols: set[str] = field(default_factory=set)
    intermediary_field_symbols: set[str] = field(default_factory=set)
    intermediary_class_refs: set[str] = field(default_factory=set)
    minecraft_class_refs: set[str] = field(default_factory=set)
    parse_errors: dict[str, str] = field(default_factory=dict)

    @property
    def looks_like_forge_srg(self) -> bool:
        return len(self.srg_symbols) > 0

    @property
    def looks_like_fabric_intermediary(self) -> bool:
        return (
            len(self.intermediary_method_symbols) > 0
            or len(self.intermediary_class_refs) > 0
        )


def summarize_jar_symbols(jar_path: str | Path) -> JarSymbolSummary:
    jar_path = Path(jar_path)
    summary = JarSymbolSummary(class_file_count=0)

    with zipfile.ZipFile(jar_path) as zf:
        class_files = [n for n in zf.namelist() if n.endswith(".class")]
        summary.class_file_count = len(class_files)

        for name in class_files:
            data = zf.read(name)
            try:
                utf8s = read_utf8_constants(data)
            except Exception as e:  # noqa: BLE001 — recorded, not swallowed
                summary.parse_errors[name] = str(e)
                continue

            for s in utf8s:
                if _SRG_METHOD_RE.match(s) or _SRG_FIELD_RE.match(s):
                    summary.srg_symbols.add(s)
                if _INTERMEDIARY_METHOD_RE.match(s):
                    summary.intermediary_method_symbols.add(s)
                if _INTERMEDIARY_FIELD_RE.match(s):
                    summary.intermediary_field_symbols.add(s)
                if _INTERMEDIARY_CLASS_RE.search(s):
                    summary.intermediary_class_refs.add(s)
                if s.startswith("net/minecraft/"):
                    summary.minecraft_class_refs.add(s)

    return summary
