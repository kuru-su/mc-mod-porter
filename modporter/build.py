"""Drives a scaffolded project's Gradle wrapper and parses javac's output
into a structured report, instead of a wall of text.

Calls the wrapper jar directly rather than gradlew/gradlew.bat: that avoids
platform-specific shell quoting, and lets us pick which JDK runs Gradle.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from modporter import ModPorterError, tools

# Loom itself needs Java 25, whatever the Minecraft version it builds for.
MIN_GRADLE_JAVA = 25


class BuildToolingUnavailable(ModPorterError):
    """Raised when the build can't be run at all."""


@dataclass
class CompileError:
    file: str
    line: int
    message: str


@dataclass
class BuildReport:
    succeeded: bool
    raw_output: str
    errors: list[CompileError] = field(default_factory=list)
    jar: Path | None = None

    def summary_line(self) -> str:
        if self.succeeded:
            return "BUILD SUCCEEDED"
        if self.errors:
            return f"BUILD FAILED: {len(self.errors)} compile error(s)"
        return "BUILD FAILED before compiling (not a code problem)"

    @property
    def gradle_failure(self) -> str:
        """Gradle's own explanation, for failures that aren't compile errors."""
        m = re.search(r"\* What went wrong:\n(.*?)\n\* Try:", self.raw_output, re.DOTALL)
        return m.group(1).strip() if m else self.raw_output[-2000:].strip()


# javac's format: "<path>:<line>: error: <message>", then the source line, a
# caret, and for missing symbols "  symbol:   method foo(int)".
_JAVAC_ERROR_RE = re.compile(r"^\s*(?P<file>\S.*?):(?P<line>\d+): error: (?P<message>.+)$")
_SYMBOL_RE = re.compile(r"^\s*symbol:\s+(.+)$")


def _parse_javac_errors(output: str) -> list[CompileError]:
    errors: list[CompileError] = []
    for line in output.splitlines():
        if m := _JAVAC_ERROR_RE.match(line):
            errors.append(CompileError(m["file"], int(m["line"]), m["message"]))
        elif errors and (m := _SYMBOL_RE.match(line)):
            if "(symbol: " not in errors[-1].message:
                errors[-1].message += f" (symbol: {m[1]})"
    # Gradle prints a failed task's errors twice: live, and in its summary.
    return list({(e.file, e.line, e.message): e for e in errors}.values())


def _built_jar(project_dir: Path) -> Path | None:
    jars = [p for p in (project_dir / "build" / "libs").glob("*.jar") if "-sources" not in p.name]
    return max(jars, key=lambda p: p.stat().st_mtime, default=None)


def compile_project(
    project_dir: Path,
    java_version: int = 8,
    jdk_dir: Path = tools.DEFAULT_JDK_DIR,
    timeout: int = 1800,
) -> BuildReport:
    """Runs a full Gradle `build` of a project made by scaffold.py. On success
    the report carries the finished mod jar."""
    needed = max(MIN_GRADLE_JAVA, java_version)
    java_exe = tools.find_java(needed, jdk_dir)
    if java_exe is None:
        raise BuildToolingUnavailable(
            f"No Java {needed}+ found (looked in {jdk_dir}, JAVA_HOME and PATH). "
            "See the README for JDK setup."
        )
    java_exe = java_exe.resolve()
    project_dir = Path(project_dir).resolve()
    cmd = [
        str(java_exe),
        # A user's own gradle.properties may name another JDK; this wins.
        f"-Dorg.gradle.java.home={java_exe.parent.parent}",
        "-cp",
        str(project_dir / "gradle" / "wrapper" / "gradle-wrapper.jar"),
        "org.gradle.wrapper.GradleWrapperMain",
        "build",
        "--console=plain",
    ]
    try:
        result = subprocess.run(
            cmd,
            cwd=project_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        raise BuildToolingUnavailable(f"Gradle did not finish within {timeout} seconds") from e

    output = result.stdout + result.stderr
    errors = _parse_javac_errors(output)
    for error in errors:
        path = Path(error.file)
        if path.is_relative_to(project_dir):
            error.file = path.relative_to(project_dir).as_posix()
    succeeded = result.returncode == 0
    jar = _built_jar(project_dir) if succeeded else None
    return BuildReport(succeeded=succeeded, raw_output=output, errors=errors, jar=jar)
