import shutil
import struct
import subprocess
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from modporter.classfile import JarSymbolSummary
from modporter.remap import RemapError, RemapReport, _cached, _run, _unbundled_server_jar, port_fabric_mod_source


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
        mock_run.assert_called_once_with("fake-tool", ["--arg"], tools_dir=Path("tools"))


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


def _jar_referencing(tmp_path, class_name):
    name = class_name.encode()
    # Smallest thing the constant-pool reader accepts: header + one Utf8.
    data = b"\xca\xfe\xba\xbe\0\0\0\x34" + struct.pack(">HBH", 2, 1, len(name)) + name
    jar = tmp_path / "mod.jar"
    with zipfile.ZipFile(jar, "w") as zf:
        zf.writestr("a/B.class", data)
    return jar


def test_mod_with_mojang_names_needs_no_remap(tmp_path):
    jar = _jar_referencing(tmp_path, "net/minecraft/client/Minecraft")
    assert port_fabric_mod_source(jar, "26.2").output_jar == jar


def test_mod_with_mojang_names_cannot_go_back_to_obfuscated_versions(tmp_path):
    jar = _jar_referencing(tmp_path, "net/minecraft/client/Minecraft")
    with pytest.raises(RemapError, match="not supported"):
        port_fabric_mod_source(jar, "1.21.1")


def test_remaps_with_the_target_versions_mapping(tmp_path):
    jar = _jar_referencing(tmp_path, "net/minecraft/class_310")
    out = tmp_path / "out.jar"

    def fake_run(tool, args, tools_dir, step):
        assert str(tmp_path / "target.tiny") in args
        shutil.copy(jar, out)

    with (
        patch("modporter.remap.build_intermediary_vanilla_jar") as vanilla,
        patch("modporter.fabric_mappings.named_tiny_path", return_value=tmp_path / "target.tiny"),
        patch("modporter.remap._run", side_effect=fake_run),
    ):
        port_fabric_mod_source(jar, "1.16.5", output_path=out)
    assert vanilla.call_args.args[0] == "1.16.5"


def test_cached_leaves_nothing_behind_when_the_tool_fails(tmp_path):
    def broken(out):
        out.write_bytes(b"half a jar")
        raise RemapError("killed")

    with pytest.raises(RemapError):
        _cached(tmp_path / "x.jar", broken)
    assert list(tmp_path.iterdir()) == []


def test_server_jar_is_taken_out_of_the_bundle(tmp_path):
    bundle = tmp_path / "server.jar"
    with zipfile.ZipFile(bundle, "w") as zf:
        zf.writestr("META-INF/libraries/lib.jar", b"no")
        zf.writestr("META-INF/versions/1.20.1/server-1.20.1.jar", b"the real one")
    with patch("modporter.mappings.fetch_vanilla_jar", return_value=bundle):
        assert _unbundled_server_jar("1.20.1", tmp_path).read_bytes() == b"the real one"
