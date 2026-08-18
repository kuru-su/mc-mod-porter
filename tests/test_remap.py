import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from modporter.classfile import JarSymbolSummary
from modporter.remap import RemapError, RemapReport, _run, port_fabric_mod_source


def test_summary_line_counts_resolved_symbols():
    before = JarSymbolSummary(
        class_file_count=1,
        intermediary_method_symbols={"method_1", "method_2"},
        intermediary_field_symbols={"field_1"},
    )
    after = JarSymbolSummary(class_file_count=1)  # everything resolved
    report = RemapReport(output_jar=Path("out.jar"), before=before, after=after)
    assert report.summary_line() == "3/3 symbols resolved to human-readable names"
    assert report.unresolved_symbols == set()


def test_summary_line_with_leftover_mixin_field():
    before = JarSymbolSummary(
        class_file_count=1,
        intermediary_method_symbols={"method_1", "method_2"},
        intermediary_field_symbols={"field_1"},
    )
    after = JarSymbolSummary(class_file_count=1, intermediary_field_symbols={"field_1"})
    report = RemapReport(output_jar=Path("out.jar"), before=before, after=after)
    assert report.summary_line() == "2/3 symbols resolved to human-readable names"
    assert report.unresolved_symbols == {"field_1"}


def test_unresolved_symbols_combines_srg_and_intermediary():
    after = JarSymbolSummary(
        class_file_count=1,
        srg_symbols={"func_1_a"},
        intermediary_method_symbols={"method_1"},
        intermediary_field_symbols={"field_1"},
    )
    report = RemapReport(
        output_jar=Path("out.jar"),
        before=JarSymbolSummary(class_file_count=1),
        after=after,
    )
    assert report.unresolved_symbols == {"func_1_a", "method_1", "field_1"}


def test_run_raises_remap_error_on_failure():
    fake_result = subprocess.CompletedProcess(
        args=["java", "-jar", "tool.jar"], returncode=1, stdout="", stderr="boom: something broke"
    )
    with patch("modporter.tools.run_tool", return_value=fake_result) as mock_run:
        with pytest.raises(RemapError, match="boom: something broke"):
            _run("fake-tool", ["--arg"], Path("tools"), "doing a thing")
        mock_run.assert_called_once_with("fake-tool", ["--arg"], tools_dir=Path("tools"), check=False)


def test_run_returns_result_on_success():
    fake_result = subprocess.CompletedProcess(
        args=["java", "-jar", "tool.jar"], returncode=0, stdout="ok", stderr=""
    )
    with patch("modporter.tools.run_tool", return_value=fake_result):
        result = _run("fake-tool", ["--arg"], Path("tools"), "doing a thing")
        assert result.returncode == 0


def test_run_error_message_includes_step_description():
    fake_result = subprocess.CompletedProcess(
        args=["java", "-jar", "tool.jar"], returncode=1, stdout="", stderr="details"
    )
    with patch("modporter.tools.run_tool", return_value=fake_result):
        with pytest.raises(RemapError, match="doing a thing"):
            _run("fake-tool", [], Path("tools"), "doing a thing")


def test_port_fabric_mod_source_delegates_with_target_version_as_the_mapping_version():
    # The whole point of this wrapper is that it passes the *target*
    # version straight through as the mapping version, not the mod's own
    # original version — that's what lets a plain Yarn rename (e.g. a
    # package move) resolve for free instead of needing a rule.
    with patch("modporter.remap.remap_fabric_mod_to_named") as mock_remap:
        mock_remap.return_value = "sentinel-report"
        result = port_fabric_mod_source(Path("MyMod.jar"), "1.16.5")

    mock_remap.assert_called_once()
    args = mock_remap.call_args.args
    assert args[0] == Path("MyMod.jar")
    assert args[1] == "1.16.5"
    assert result == "sentinel-report"
