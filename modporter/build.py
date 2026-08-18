"""Drives a scaffolded project's Gradle wrapper and parses javac's output
into a structured report, instead of a wall of text.

Deliberately calls the wrapper jar directly (`java -cp gradle-wrapper.jar
org.gradle.wrapper.GradleWrapperMain ...`) rather than shelling out to
gradlew/gradlew.bat — avoids platform-specific shell-script quoting/exec
issues and lets us pick which JDK runs Gradle explicitly (see
tools.find_local_jdk_java; Loom needs a fairly recent Gradle+JDK to even
resolve its own plugin, found by hitting the real version-mismatch errors
during development — see scaffold.py's comments).
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from modporter import tools


class BuildToolingUnavailable(Exception):
    """Raised when no suitable local JDK is found to run Gradle itself."""


@dataclass
class CompileError:
    file: str
    line: int | None
    message: str


@dataclass
class BuildReport:
    succeeded: bool
    raw_output: str
    errors: list[CompileError] = field(default_factory=list)

    def summary_line(self) -> str:
        if self.succeeded:
            return "BUILD SUCCEEDED"
        return f"BUILD FAILED — {len(self.errors)} compile error(s)"


# javac's standard one-error-per-line-plus-caret-plus-detail format:
#   <path>:<line>: error: <message>
_JAVAC_ERROR_RE = re.compile(r"^(?P<file>.+?):(?P<line>\d+): error: (?P<message>.+)$")


def _parse_javac_errors(output: str) -> list[CompileError]:
    # Gradle's console reprints a failed task's error output in its final
    # "* What went wrong" summary as well as the live task log — found by
    # comparing counts against javac's own "N errors" line, which disagreed
    # with our parsed count on a real large port. Dedupe on (file, line,
    # message) so the same real error reported twice doesn't look like two
    # different problems.
    seen: dict[tuple[str, int, str], CompileError] = {}
    for line in output.splitlines():
        m = _JAVAC_ERROR_RE.match(line)
        if m:
            key = (m.group("file"), int(m.group("line")), m.group("message"))
            seen.setdefault(key, CompileError(file=key[0], line=key[1], message=key[2]))
    return list(seen.values())


def compile_project(
    project_dir: Path,
    task: str = "compileJava",
    jdk_major_version: int = 21,
    jdk_dir: Path = tools.DEFAULT_JDK_DIR,
    timeout: int | None = 600,
) -> BuildReport:
    """Runs `<task>` (default compileJava — cheaper than a full `build`,
    and it's the compile errors we actually want to see) against a project
    scaffolded by scaffold.py, using a local portable JDK (Loom needs a
    newer JVM to run Gradle than the mods it builds typically target — see
    module docstring)."""
    java_exe = tools.find_local_jdk_java(jdk_major_version, jdk_dir)
    if java_exe is None:
        raise BuildToolingUnavailable(
            f"No local Java {jdk_major_version}+ runtime found under {jdk_dir}. "
            "See README for JDK setup."
        )

    project_dir = Path(project_dir).resolve()
    wrapper_jar = project_dir / "gradle" / "wrapper" / "gradle-wrapper.jar"
    cmd = [
        str(java_exe.resolve()),
        "-cp",
        str(wrapper_jar),
        "org.gradle.wrapper.GradleWrapperMain",
        task,
        "--console=plain",
    ]
    result = subprocess.run(
        cmd,
        cwd=project_dir,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    output = result.stdout + result.stderr
    errors = _parse_javac_errors(output)
    succeeded = result.returncode == 0 and not errors
    return BuildReport(succeeded=succeeded, raw_output=output, errors=errors)
