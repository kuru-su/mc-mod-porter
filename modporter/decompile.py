"""Decompile a (already-remapped, human-readable-named) jar to real Java
source using Vineflower.

Vineflower's own class files require a Java 17+ runtime to execute, which
this project's other tools don't need — see tools.find_local_jdk_java. If
no matching local JDK is found, decompile_jar raises rather than silently
trying the (likely too old) `java` on PATH, since that fails with a
confusing UnsupportedClassVersionError instead of a clear message.
"""

from __future__ import annotations

from pathlib import Path

from modporter import tools


class DecompilerUnavailable(Exception):
    """Raised when no Java 17+ runtime can be found to run Vineflower."""


class DecompileError(Exception):
    """Raised when Vineflower itself fails (bad input jar, etc)."""


def decompile_jar(
    jar_path: Path,
    output_dir: Path,
    tools_dir: Path = tools.DEFAULT_TOOLS_DIR,
    jdk_dir: Path = tools.DEFAULT_JDK_DIR,
) -> Path:
    """Decompiles jar_path into output_dir (created if needed) as a Java
    source tree (plus any non-.class resources from the jar, unpacked
    alongside it — this is Vineflower's normal output shape, not something
    we post-process). Returns output_dir."""
    java_exe = tools.find_local_jdk_java(17, jdk_dir)
    if java_exe is None:
        raise DecompilerUnavailable(
            "No local Java 17+ runtime found under "
            f"{jdk_dir} (looked for a 'jdk-17.*' folder from a Temurin zip "
            "extraction). Vineflower needs Java 17+ to run — see README for "
            "JDK setup."
        )

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    result = tools.run_tool(
        "vineflower",
        [str(jar_path), str(output_dir)],
        tools_dir=tools_dir,
        java_executable=java_exe,
        check=False,
    )
    if result.returncode != 0:
        raise DecompileError(
            f"Vineflower failed on {jar_path.name} (exit={result.returncode}):\n"
            f"{result.stderr[-4000:]}"
        )
    return output_dir
