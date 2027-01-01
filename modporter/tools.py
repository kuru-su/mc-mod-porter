"""Download and run the external Java tools this project orchestrates,
instead of reimplementing what they do:

  - mergetool:       Forge's client+server vanilla jar merger
  - tiny-remapper:   Fabric's bytecode renamer
  - vineflower:      decompiler

We run this downloaded code via `java -jar`, so every version is pinned
together with its sha256 (cross-checked against the maven host's published
checksum). Bumping a version means updating both and re-validating a port.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from modporter.net import HOME_DIR, fetch_bytes

DEFAULT_TOOLS_DIR = HOME_DIR / "tools"
DEFAULT_JDK_DIR = HOME_DIR / "jdk"


@dataclass(frozen=True)
class ToolSpec:
    base_url: str
    group: str
    artifact: str
    version: str
    sha256: str
    classifier: str | None = None

    @property
    def jar_filename(self) -> str:
        suffix = f"-{self.classifier}" if self.classifier else ""
        return f"{self.artifact}-{self.version}{suffix}.jar"

    @property
    def url(self) -> str:
        group_path = self.group.replace(".", "/")
        return f"{self.base_url}/{group_path}/{self.artifact}/{self.version}/{self.jar_filename}"


TOOL_SPECS: dict[str, ToolSpec] = {
    "mergetool": ToolSpec(
        "https://maven.minecraftforge.net", "net.minecraftforge", "mergetool", "1.2.3",
        "d1b376df7e1dbe2c19a8c8c1c38b7f9db3abc2054ec0d3b964b45e1cb6aa307f", "fatjar",
    ),
    "tiny-remapper": ToolSpec(
        "https://maven.fabricmc.net", "net.fabricmc", "tiny-remapper", "0.14.0",
        "9dbaf8030981338373abe029cd9c07732bff437887a56de1735ba2c3c76b0acf", "fat",
    ),
    "vineflower": ToolSpec(
        "https://repo1.maven.org/maven2", "org.vineflower", "vineflower", "1.12.0",
        "1dfcfe974395734fa467ce620661c7623d05ba83670de0529b1fbd63ff548b9d",
    ),
}

_JAVA_EXE = "java.exe" if os.name == "nt" else "java"


def _java_home_version(java_home: Path) -> int | None:
    """Major version from a JDK's own `release` file, else its folder name."""
    try:
        text = (java_home / "release").read_text(encoding="utf-8", errors="replace")
        m = re.search(r'JAVA_VERSION="(?:1\.)?(\d+)', text)
    except OSError:
        m = re.search(r"jdk-?(?:1\.)?(\d+)", java_home.name)
    return int(m.group(1)) if m else None


def find_java(min_version: int, jdk_dir: Path = DEFAULT_JDK_DIR) -> Path | None:
    """The oldest available Java that is at least min_version, from portable
    JDKs under jdk_dir, then JAVA_HOME and PATH. Oldest, because Gradle and
    Loom lag behind brand-new Java releases."""
    homes = [h for d in sorted(jdk_dir.glob("*")) for h in (d, d / "Contents" / "Home")]
    if os.environ.get("JAVA_HOME"):
        homes.append(Path(os.environ["JAVA_HOME"]))
    on_path = shutil.which("java")
    if on_path:
        homes.append(Path(on_path).resolve().parent.parent)

    found = []
    for home in homes:
        exe = home / "bin" / _JAVA_EXE
        version = _java_home_version(home) if exe.exists() else None
        if version is not None and version >= min_version:
            found.append((version, exe))
    return min(found, key=lambda f: f[0])[1] if found else None


def ensure_tool(name: str, tools_dir: Path = DEFAULT_TOOLS_DIR) -> Path:
    """Downloads (if not already present) and integrity-checks a tool jar,
    returning its local path."""
    if name not in TOOL_SPECS:
        raise KeyError(f"unknown tool '{name}', known tools: {sorted(TOOL_SPECS)}")
    spec = TOOL_SPECS[name]
    dest = tools_dir / spec.jar_filename
    fetch_bytes(spec.url, dest, checksum=spec.sha256)
    return dest


def run_tool(
    name: str,
    args: list[str],
    tools_dir: Path = DEFAULT_TOOLS_DIR,
    *,
    java_executable: str | Path | None = None,
) -> subprocess.CompletedProcess:
    """Ensures the tool is downloaded, then runs `java -jar <tool> <args>`.
    The caller checks the return code."""
    java = java_executable or find_java(8) or "java"
    cmd = [str(java), "-jar", str(ensure_tool(name, tools_dir)), *args]
    return subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
