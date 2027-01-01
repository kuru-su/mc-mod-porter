"""Decompile a (already-remapped, human-readable-named) jar to real Java
source using Vineflower.

Vineflower needs Java 17+ to run. If none is found, decompile_jar raises
rather than trying an older one, which would fail with a confusing
UnsupportedClassVersionError.
"""

from __future__ import annotations

from pathlib import Path

from modporter import ModPorterError, tools


class DecompilerUnavailable(ModPorterError):
    """Raised when no Java 17+ runtime can be found to run Vineflower."""


class DecompileError(ModPorterError):
    """Raised when Vineflower itself fails (bad input jar, etc)."""


def decompile_jar(
    jar_path: Path,
    output_dir: Path,
    tools_dir: Path = tools.DEFAULT_TOOLS_DIR,
    jdk_dir: Path = tools.DEFAULT_JDK_DIR,
    library: Path | None = None,
) -> Path:
    """Decompiles jar_path into output_dir (created if needed) as a Java
    source tree (plus any non-.class resources from the jar, unpacked
    alongside it — this is Vineflower's normal output shape, not something
    we post-process). library is the Minecraft jar the mod compiles against:
    it gives the decompiler the type hierarchy it needs for correct casts
    and generics. Returns output_dir."""
    java_exe = tools.find_java(17, jdk_dir)
    if java_exe is None:
        raise DecompilerUnavailable(
            f"No Java 17+ found (looked in {jdk_dir}, JAVA_HOME and PATH). "
            "See the README for JDK setup."
        )

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    result = tools.run_tool(
        "vineflower",
        [*([f"-e={library}"] if library else []), str(jar_path), str(output_dir)],
        tools_dir=tools_dir,
        java_executable=java_exe,
    )
    if result.returncode != 0:
        raise DecompileError(
            f"Vineflower failed on {jar_path.name} (exit={result.returncode}):\n"
            f"{result.stderr[-4000:]}"
        )
    return output_dir
