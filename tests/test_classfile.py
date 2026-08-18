import struct
import zipfile

import pytest

from modporter.classfile import read_utf8_constants, summarize_jar_symbols


def _u2(v: int) -> bytes:
    return struct.pack(">H", v)


def _u4(v: int) -> bytes:
    return struct.pack(">I", v)


def _utf8_entry(s: str) -> bytes:
    encoded = s.encode("utf-8")
    return b"\x01" + _u2(len(encoded)) + encoded


def _class_header(cp_count: int) -> bytes:
    return b"\xca\xfe\xba\xbe" + b"\x00\x00" + b"\x00\x34" + _u2(cp_count)


def _class_bytes_with_utf8s(strings: list[str]) -> bytes:
    """A minimal (not loadable, but structurally valid for our parser)
    class file whose constant pool is entirely Utf8 entries."""
    entries = b"".join(_utf8_entry(s) for s in strings)
    return _class_header(len(strings) + 1) + entries


def _class_bytes_with_long_then_utf8() -> bytes:
    """Exercises the JVM's "Long/Double occupy two constant-pool indices"
    rule: index 4 is the Long, index 5 is the unusable phantom slot, and
    the next real entry lands at index 6. A parser that doesn't account for
    this will misread everything after the Long."""
    entry1 = _utf8_entry("Hello")  # index 1
    entry2 = b"\x07" + _u2(1)  # index 2: Class -> name_index 1
    entry3 = b"\x03" + _u4(42)  # index 3: Integer 42
    entry4 = b"\x05" + struct.pack(">q", 123456789012)  # index 4 (+ phantom index 5)
    entry6 = _utf8_entry("World")  # index 6
    entry7 = b"\x0c" + _u2(1) + _u2(6)  # index 7: NameAndType(name=1, desc=6)
    entry8 = b"\x0a" + _u2(2) + _u2(7)  # index 8: Methodref(class=2, nt=7)
    entry9 = _utf8_entry("field_1234_a")  # index 9

    body = entry1 + entry2 + entry3 + entry4 + entry6 + entry7 + entry8 + entry9
    # highest index used is 9, so constant_pool_count = 10 (count is highest+1)
    return _class_header(10) + body


def test_reads_simple_utf8_entries():
    data = _class_bytes_with_utf8s(["Hello", "World", "net/minecraft/class_1657"])
    assert read_utf8_constants(data) == ["Hello", "World", "net/minecraft/class_1657"]


def test_handles_long_phantom_slot():
    data = _class_bytes_with_long_then_utf8()
    assert read_utf8_constants(data) == ["Hello", "World", "field_1234_a"]


def test_empty_constant_pool():
    data = _class_header(1)  # cp_count=1 means zero entries (indices start at 1)
    assert read_utf8_constants(data) == []


def test_unknown_tag_raises():
    bad = _class_header(2) + b"\x63"  # tag 99 doesn't exist
    with pytest.raises(ValueError):
        read_utf8_constants(bad)


def _make_jar(tmp_path, name, class_entries: dict[str, list[str]]):
    jar_path = tmp_path / name
    with zipfile.ZipFile(jar_path, "w") as zf:
        for class_name, utf8s in class_entries.items():
            zf.writestr(class_name, _class_bytes_with_utf8s(utf8s))
    return jar_path


def test_summarize_detects_forge_srg(tmp_path):
    jar = _make_jar(
        tmp_path,
        "forge-like.jar",
        {"a/b/Mod.class": ["func_71024_bL", "field_74330_P", "net/minecraft/entity/player/PlayerEntity"]},
    )
    summary = summarize_jar_symbols(jar)
    assert summary.class_file_count == 1
    assert summary.srg_symbols == {"func_71024_bL", "field_74330_P"}
    assert summary.looks_like_forge_srg
    assert not summary.looks_like_fabric_intermediary
    assert "net/minecraft/entity/player/PlayerEntity" in summary.minecraft_class_refs


def test_summarize_detects_fabric_intermediary(tmp_path):
    jar = _make_jar(
        tmp_path,
        "fabric-like.jar",
        {"a/b/Mod.class": ["method_7589", "field_7752", "net/minecraft/class_1657"]},
    )
    summary = summarize_jar_symbols(jar)
    assert summary.intermediary_method_symbols == {"method_7589"}
    assert summary.intermediary_field_symbols == {"field_7752"}
    assert "net/minecraft/class_1657" in summary.intermediary_class_refs
    assert summary.looks_like_fabric_intermediary
    assert not summary.looks_like_forge_srg


def test_summarize_handles_clean_deobfuscated_jar(tmp_path):
    jar = _make_jar(
        tmp_path,
        "clean.jar",
        {"a/b/Mod.class": ["getSaturationLevel", "net/minecraft/entity/player/PlayerEntity"]},
    )
    summary = summarize_jar_symbols(jar)
    assert not summary.looks_like_forge_srg
    assert not summary.looks_like_fabric_intermediary


def test_summarize_records_parse_errors_without_crashing(tmp_path):
    jar_path = tmp_path / "corrupt.jar"
    with zipfile.ZipFile(jar_path, "w") as zf:
        zf.writestr("good.class", _class_bytes_with_utf8s(["fine"]))
        zf.writestr("bad.class", _class_header(2) + b"\x63")  # unknown tag
    summary = summarize_jar_symbols(jar_path)
    assert summary.class_file_count == 2
    assert "bad.class" in summary.parse_errors
    assert "good.class" not in summary.parse_errors
