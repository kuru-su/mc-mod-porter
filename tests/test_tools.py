import pytest

from modporter.tools import TOOL_SPECS, ToolSpec, ensure_tool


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
