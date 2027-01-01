import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from modporter.decompile import DecompileError, DecompilerUnavailable, decompile_jar

_EXE_NAME = "java.exe" if os.name == "nt" else "java"


def test_raises_decompiler_unavailable_without_matching_jdk(tmp_path, monkeypatch):
    empty_jdk_dir = tmp_path / "no-jdk-here"
    monkeypatch.setattr("modporter.tools.find_java", lambda *a: None)
    with pytest.raises(DecompilerUnavailable, match="Java 17"):
        decompile_jar(Path("whatever.jar"), tmp_path / "out", jdk_dir=empty_jdk_dir)


def test_raises_decompile_error_on_tool_failure(tmp_path):
    fake_java = tmp_path / "jdk-17.0.1+1" / "bin" / _EXE_NAME
    fake_java.parent.mkdir(parents=True)
    fake_java.write_text("not a real binary, just needs to exist")

    fake_result = subprocess.CompletedProcess(
        args=["java", "-jar", "vineflower.jar"], returncode=1, stdout="", stderr="bad input jar"
    )
    with patch("modporter.tools.run_tool", return_value=fake_result):
        with pytest.raises(DecompileError, match="bad input jar"):
            decompile_jar(Path("whatever.jar"), tmp_path / "out", jdk_dir=tmp_path)


def test_creates_output_dir_and_calls_vineflower_with_correct_java(tmp_path):
    fake_java = tmp_path / "jdk-17.0.1+1" / "bin" / _EXE_NAME
    fake_java.parent.mkdir(parents=True)
    fake_java.write_text("stand-in")

    fake_result = subprocess.CompletedProcess(
        args=["java", "-jar", "vineflower.jar"], returncode=0, stdout="ok", stderr=""
    )
    out_dir = tmp_path / "does" / "not" / "exist" / "yet"
    with patch("modporter.tools.run_tool", return_value=fake_result) as mock_run:
        result = decompile_jar(Path("input.jar"), out_dir, jdk_dir=tmp_path)

    assert result == out_dir
    assert out_dir.exists()
    _, kwargs = mock_run.call_args
    assert kwargs["java_executable"] == fake_java
    args, _ = mock_run.call_args
    assert args[0] == "vineflower"
    assert args[1] == ["input.jar", str(out_dir)]
