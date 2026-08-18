import os

import pytest

from modporter.tools import TOOL_SPECS, ToolSpec, ensure_tool, find_local_jdk_java


def test_toolspec_url_construction():
    spec = ToolSpec("https://example.com/maven", "net.example", "widget", "1.0", "all")
    assert spec.jar_filename == "widget-1.0-all.jar"
    assert spec.url == "https://example.com/maven/net/example/widget/1.0/widget-1.0-all.jar"


def test_toolspec_no_classifier():
    spec = ToolSpec("https://example.com/maven", "net.example", "widget", "1.0")
    assert spec.jar_filename == "widget-1.0.jar"


def test_ensure_tool_rejects_unknown_name():
    with pytest.raises(KeyError):
        ensure_tool("not-a-real-tool")


def test_all_known_tools_have_valid_specs():
    # Sanity check the registry itself: every spec should produce a
    # well-formed maven URL without raising.
    for name, spec in TOOL_SPECS.items():
        assert spec.url.startswith("https://"), name
        assert spec.jar_filename.endswith(".jar"), name


def _touch_fake_java(jdk_dir, folder_name):
    exe_name = "java.exe" if os.name == "nt" else "java"
    exe = jdk_dir / folder_name / "bin" / exe_name
    exe.parent.mkdir(parents=True)
    exe.write_text("stand-in")
    return exe


def test_find_local_jdk_java_missing_dir_returns_none(tmp_path):
    assert find_local_jdk_java(17, tmp_path / "does-not-exist") is None


def test_find_local_jdk_java_finds_matching_version(tmp_path):
    expected = _touch_fake_java(tmp_path, "jdk-17.0.20+8")
    assert find_local_jdk_java(17, tmp_path) == expected


def test_find_local_jdk_java_ignores_wrong_version(tmp_path):
    _touch_fake_java(tmp_path, "jdk-8.0.333")
    assert find_local_jdk_java(17, tmp_path) is None


def test_find_local_jdk_java_does_not_confuse_17_and_170(tmp_path):
    # A folder named "jdk-170.x" should not match a search for major
    # version 17 — the prefix check must include the trailing dot.
    _touch_fake_java(tmp_path, "jdk-170.0.1")
    assert find_local_jdk_java(17, tmp_path) is None


def test_find_local_jdk_java_picks_one_of_multiple_matches(tmp_path):
    _touch_fake_java(tmp_path, "jdk-17.0.1+1")
    expected = _touch_fake_java(tmp_path, "jdk-17.0.20+8")
    # Sorted order means the higher patch version wins here; the important
    # guarantee is just "returns *a* valid match, deterministically".
    result = find_local_jdk_java(17, tmp_path)
    assert result in (
        tmp_path / "jdk-17.0.1+1" / "bin" / ("java.exe" if os.name == "nt" else "java"),
        expected,
    )
