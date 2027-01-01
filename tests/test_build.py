import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from modporter.build import (
    BuildReport,
    BuildToolingUnavailable,
    CompileError,
    _parse_javac_errors,
    compile_project,
)

SAMPLE_JAVAC_OUTPUT = """\
> Task :compileJava
warning: [options] source value 8 is obsolete and will be removed in a future release
C:\\project\\src\\main\\java\\a\\Foo.java:12: error: cannot find symbol
import net.minecraft.util.PacketByteBuf;
                         ^
  symbol:   class PacketByteBuf
  location: package net.minecraft.util
C:\\project\\src\\main\\java\\a\\Bar.java:76: error: method blit(int,int,int,int,int,int) cannot be applied
               mc.inGameHud.blit(x, y, 27, 0, 9, 9);
                           ^

BUILD FAILED in 5s
"""


def test_parse_javac_errors_extracts_file_line_message():
    errors = _parse_javac_errors(SAMPLE_JAVAC_OUTPUT)
    assert len(errors) == 2
    assert errors[0] == CompileError(
        file="C:\\project\\src\\main\\java\\a\\Foo.java", line=12,
        message="cannot find symbol (symbol: class PacketByteBuf)",
    )
    assert errors[1].file.endswith("Bar.java")
    assert errors[1].line == 76


def test_parse_javac_errors_dedupes_gradle_double_printed_errors():
    # Regression test: Gradle reprints a failed task's error lines in its
    # final "* What went wrong" summary as well as the live task log — found
    # on a real large port where the parsed count (200) didn't match javac's
    # own "100 errors" summary line.
    doubled = SAMPLE_JAVAC_OUTPUT + "\n* What went wrong:\n" + SAMPLE_JAVAC_OUTPUT
    errors = _parse_javac_errors(doubled)
    assert len(errors) == 2


def test_parse_javac_errors_ignores_warnings_and_non_error_lines():
    text = "warning: something\nBUILD FAILED in 5s\n> Task :compileJava\n"
    assert _parse_javac_errors(text) == []


def test_parse_javac_errors_empty_on_success():
    assert _parse_javac_errors("BUILD SUCCESSFUL in 3s\n") == []


def test_build_report_summary_line_success():
    report = BuildReport(succeeded=True, raw_output="")
    assert report.summary_line() == "BUILD SUCCEEDED"


def test_build_report_summary_line_failure():
    report = BuildReport(
        succeeded=False,
        raw_output="",
        errors=[CompileError("a.java", 1, "x"), CompileError("b.java", 2, "y")],
    )
    assert report.summary_line() == "BUILD FAILED: 2 compile error(s)"


def test_compile_project_raises_when_no_jdk_found(tmp_path, monkeypatch):
    monkeypatch.setattr("modporter.tools.find_java", lambda *a: None)
    with pytest.raises(BuildToolingUnavailable, match="Java 25"):
        compile_project(tmp_path, jdk_dir=tmp_path / "no-jdk-here")


def test_compile_project_uses_absolute_paths_regardless_of_input(tmp_path, monkeypatch):
    # Regression test: an earlier version passed a *relative* wrapper-jar
    # path while also setting subprocess cwd to that same relative project
    # dir, which resolved the classpath against the wrong (already-inside)
    # directory and silently failed with ClassNotFoundException instead of
    # running the build at all.
    exe_name = "java.exe" if os.name == "nt" else "java"
    fake_java = tmp_path / "jdk-25.0.1+1" / "bin" / exe_name
    fake_java.parent.mkdir(parents=True)
    fake_java.write_text("stand-in")

    project_dir = tmp_path / "myproject"
    (project_dir / "gradle" / "wrapper").mkdir(parents=True)
    (project_dir / "gradle" / "wrapper" / "gradle-wrapper.jar").write_text("stand-in")

    fake_result = subprocess.CompletedProcess(args=[], returncode=0, stdout="BUILD SUCCESSFUL", stderr="")
    monkeypatch.chdir(tmp_path)  # simulate caller's cwd being *outside* the project

    with patch("subprocess.run", return_value=fake_result) as mock_run:
        # pass a *relative* project_dir, matching how this bug manifested
        compile_project(Path("myproject"), jdk_dir=tmp_path)

    call_kwargs = mock_run.call_args.kwargs
    call_args = mock_run.call_args.args[0]
    cp_index = call_args.index("-cp") + 1
    assert Path(call_args[cp_index]).is_absolute()
    assert Path(call_kwargs["cwd"]).is_absolute()


def test_gradle_failure_shows_the_reason_not_the_whole_log():
    log = "lots\n* What went wrong:\nCould not resolve x.\n> offline\n\n* Try:\n> Run with --info\n"
    report = BuildReport(succeeded=False, raw_output=log)
    assert report.gradle_failure == "Could not resolve x.\n> offline"
    assert "before compiling" in report.summary_line()


def test_compile_project_reports_success(tmp_path):
    exe_name = "java.exe" if os.name == "nt" else "java"
    fake_java = tmp_path / "jdk-25.0.1+1" / "bin" / exe_name
    fake_java.parent.mkdir(parents=True)
    fake_java.write_text("stand-in")
    project_dir = tmp_path / "myproject"
    (project_dir / "gradle" / "wrapper").mkdir(parents=True)
    (project_dir / "gradle" / "wrapper" / "gradle-wrapper.jar").write_text("stand-in")

    fake_result = subprocess.CompletedProcess(args=[], returncode=0, stdout="BUILD SUCCESSFUL", stderr="")
    libs = project_dir / "build" / "libs"
    libs.mkdir(parents=True)
    (libs / "mymod-1.0.jar").write_text("jar")
    (libs / "mymod-1.0-sources.jar").write_text("sources")
    with patch("subprocess.run", return_value=fake_result):
        report = compile_project(project_dir, jdk_dir=tmp_path)

    assert report.succeeded
    assert report.errors == []
    assert report.jar.name == "mymod-1.0.jar"
