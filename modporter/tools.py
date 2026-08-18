"""Download and run the external Java tools this project orchestrates,
instead of reimplementing what they do:

  - mergetool:       Forge's client+server vanilla jar merger
  - installertools:  Forge's mapping chain/merge utility (SRG<->official)
  - fart:            ForgeAutoRenamingTool, Forge's bytecode renamer
  - tiny-remapper:   Fabric's bytecode renamer

Every entry here is a specific version we've validated end-to-end against a
real mod jar (see project history / README) — bumping a version means
re-validating, not just editing the dict.

Downloads are cached under tools/ (gitignored) and verified against the
maven host's published .sha1 sidecar when one exists. We run arbitrary
downloaded code via `java -jar`, so integrity-checking it is not optional.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from modporter.net import fetch_bytes_nocache, fetch_text_best_effort

DEFAULT_TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"


class ToolIntegrityError(Exception):
    """Raised when a downloaded tool jar's sha1 doesn't match the maven
    host's published checksum. Never run a jar that fails this check."""


@dataclass(frozen=True)
class ToolSpec:
    base_url: str
    group: str
    artifact: str
    version: str
    classifier: str | None = None

    @property
    def jar_filename(self) -> str:
        suffix = f"-{self.classifier}" if self.classifier else ""
        return f"{self.artifact}-{self.version}{suffix}.jar"

    @property
    def url(self) -> str:
        group_path = self.group.replace(".", "/")
        return f"{self.base_url}/{group_path}/{self.artifact}/{self.version}/{self.jar_filename}"


FORGE_MAVEN = "https://maven.minecraftforge.net"
FABRIC_MAVEN = "https://maven.fabricmc.net"
MAVEN_CENTRAL = "https://repo1.maven.org/maven2"

TOOL_SPECS: dict[str, ToolSpec] = {
    "mergetool": ToolSpec(FORGE_MAVEN, "net.minecraftforge", "mergetool", "1.2.3", "fatjar"),
    "installertools": ToolSpec(
        FORGE_MAVEN, "net.minecraftforge", "installertools", "1.4.5", "fatjar"
    ),
    "fart": ToolSpec(
        FORGE_MAVEN, "net.minecraftforge", "ForgeAutoRenamingTool", "1.1.2", "all"
    ),
    "tiny-remapper": ToolSpec(FABRIC_MAVEN, "net.fabricmc", "tiny-remapper", "0.14.0", "fat"),
    # Needs a Java 17+ runtime to *execute* — our other tools run fine on
    # the ancient JRE 8 this dev machine happens to have, but Vineflower's
    # own class files are compiled to a newer bytecode target. See
    # find_local_jdk_java() / decompile.py for how that's handled.
    "vineflower": ToolSpec(MAVEN_CENTRAL, "org.vineflower", "vineflower", "1.12.0"),
}

DEFAULT_JDK_DIR = Path(__file__).resolve().parent.parent / "jdk"


def find_local_jdk_java(major_version: int, jdk_dir: Path = DEFAULT_JDK_DIR) -> Path | None:
    """Looks for a locally-extracted portable JDK matching the given major
    version under jdk_dir (e.g. jdk/jdk-17.0.20+8/, from a manual Temurin
    zip extraction — see README), and returns the path to its java
    executable, or None if nothing matching is there. Deliberately doesn't
    fall back to searching PATH/JAVA_HOME: this project's other tools rely
    on a specific already-working `java` on PATH (which may be an old JRE),
    so callers that need a newer runtime should be explicit about it rather
    than risk silently picking up the wrong one."""
    if not jdk_dir.exists():
        return None
    prefix = f"jdk-{major_version}."
    exe_name = "java.exe" if os.name == "nt" else "java"
    for entry in sorted(jdk_dir.iterdir()):
        if entry.is_dir() and entry.name.startswith(prefix):
            candidate = entry / "bin" / exe_name
            if candidate.exists():
                return candidate
    return None


def _sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def ensure_tool(name: str, tools_dir: Path = DEFAULT_TOOLS_DIR, *, force: bool = False) -> Path:
    """Downloads (if not already present) and integrity-checks a tool jar,
    returning its local path."""
    if name not in TOOL_SPECS:
        raise KeyError(f"unknown tool '{name}', known tools: {sorted(TOOL_SPECS)}")
    spec = TOOL_SPECS[name]
    dest = tools_dir / spec.jar_filename

    if dest.exists() and not force:
        return dest

    data = fetch_bytes_nocache(spec.url)

    # Some sha1 sidecars are "<hash>", others are "<hash>  <filename>" —
    # the hash is always the first whitespace-separated token either way.
    sha1_sidecar = fetch_text_best_effort(spec.url + ".sha1")
    expected_sha1 = sha1_sidecar.split()[0] if sha1_sidecar else None
    if expected_sha1 is not None:
        actual_sha1 = _sha1(data)
        if actual_sha1 != expected_sha1:
            raise ToolIntegrityError(
                f"{spec.jar_filename}: sha1 mismatch — expected {expected_sha1}, "
                f"got {actual_sha1}. Refusing to save/run this file."
            )

    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return dest


def run_tool(
    name: str,
    args: list[str],
    tools_dir: Path = DEFAULT_TOOLS_DIR,
    *,
    check: bool = True,
    java_executable: str | Path = "java",
    **subprocess_kwargs,
) -> subprocess.CompletedProcess:
    """Ensures the tool is downloaded, then runs `<java_executable> -jar
    <tool> <args>`. Defaults to whatever `java` resolves to on PATH; pass an
    explicit path (see find_local_jdk_java) for tools needing a specific
    runtime version, like Vineflower needing 17+."""
    jar_path = ensure_tool(name, tools_dir)
    cmd = [str(java_executable), "-jar", str(jar_path), *args]
    return subprocess.run(cmd, check=check, capture_output=True, text=True, **subprocess_kwargs)
