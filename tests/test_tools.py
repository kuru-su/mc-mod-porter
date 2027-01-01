import os

import pytest

from modporter.tools import TOOL_SPECS, ToolSpec, ensure_tool, find_java


def test_toolspec_url_construction():
    spec = ToolSpec("https://example.com/maven", "net.example", "widget", "1.0", "00", "all")
    assert spec.jar_filename == "widget-1.0-all.jar"
    assert spec.url == "https://example.com/maven/net/example/widget/1.0/widget-1.0-all.jar"


def test_toolspec_no_classifier():
    spec = ToolSpec("https://example.com/maven", "net.example", "widget", "1.0", "00")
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
        assert len(spec.sha256) == 64, name


@pytest.fixture(autouse=True)
def no_system_java(monkeypatch):
    monkeypatch.delenv("JAVA_HOME", raising=False)
    monkeypatch.setattr("shutil.which", lambda name: None)


def _touch_fake_java(jdk_dir, folder_name):
    exe_name = "java.exe" if os.name == "nt" else "java"
    exe = jdk_dir / folder_name / "bin" / exe_name
    exe.parent.mkdir(parents=True)
    exe.write_text("stand-in")
    return exe


def test_find_java_missing_dir_returns_none(tmp_path):
    assert find_java(17, tmp_path / "does-not-exist") is None


def test_find_java_ignores_too_old(tmp_path):
    _touch_fake_java(tmp_path, "jdk-8.0.333")
    assert find_java(17, tmp_path) is None


def test_find_java_picks_the_oldest_that_is_new_enough(tmp_path):
    for folder in ("jdk-25.0.1", "jdk-11.0.2", "jdk-26.0.1"):
        _touch_fake_java(tmp_path, folder)
    assert find_java(17, tmp_path).parent.parent.name == "jdk-25.0.1"


def test_find_java_uses_java_home_and_its_release_file(tmp_path, monkeypatch):
    exe = _touch_fake_java(tmp_path, "my-java")
    (tmp_path / "my-java" / "release").write_text('JAVA_VERSION="21.0.1"\n')
    monkeypatch.setenv("JAVA_HOME", str(tmp_path / "my-java"))
    assert find_java(21, tmp_path / "none") == exe
    assert find_java(25, tmp_path / "none") is None


def test_release_file_of_java_8_is_not_version_1(tmp_path):
    exe = _touch_fake_java(tmp_path, "old")
    (tmp_path / "old" / "release").write_text('JAVA_VERSION="1.8.0_333"\n')
    assert find_java(8, tmp_path) == exe
    assert find_java(9, tmp_path) is None
