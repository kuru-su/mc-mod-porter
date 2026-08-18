import json
import zipfile
from pathlib import Path

import pytest

from modporter.jarinfo import NotAModJar, guess_source_mc_versions, inspect_jar

FORGE_MODS_TOML = """
modLoader="javafml"
loaderVersion="[31,)"

[[mods]]
modId="examplemod"
version="1.2.3"
displayName="Example Mod"

[[dependencies.examplemod]]
    modId="minecraft"
    mandatory=true
    versionRange="[1.15,1.16)"
    ordering="NONE"
    side="BOTH"
"""

FABRIC_MOD_JSON = {
    "schemaVersion": 1,
    "id": "examplemod",
    "version": "1.2.3",
    "name": "Example Mod",
    "depends": {"minecraft": ">=1.19.2 <1.20.0"},
}


def _make_jar(tmp_path: Path, name: str, files: dict[str, str]) -> Path:
    jar_path = tmp_path / name
    with zipfile.ZipFile(jar_path, "w") as zf:
        for filename, content in files.items():
            zf.writestr(filename, content)
        zf.writestr("com/example/ExampleMod.class", b"\xca\xfe\xba\xbe")  # fake bytecode
    return jar_path


def test_forge_jar(tmp_path):
    jar = _make_jar(tmp_path, "forge-example.jar", {"META-INF/mods.toml": FORGE_MODS_TOML})
    info = inspect_jar(jar)
    assert info.loader == "forge"
    assert info.class_file_count == 1
    mod = info.primary
    assert mod.mod_id == "examplemod"
    assert mod.version == "1.2.3"
    assert mod.minecraft_version_range == "[1.15,1.16)"
    assert guess_source_mc_versions(info) == ["1.15", "1.16"]


def test_fabric_jar(tmp_path):
    jar = _make_jar(
        tmp_path, "fabric-example.jar", {"fabric.mod.json": json.dumps(FABRIC_MOD_JSON)}
    )
    info = inspect_jar(jar)
    assert info.loader == "fabric"
    mod = info.primary
    assert mod.mod_id == "examplemod"
    assert mod.minecraft_version_range == ">=1.19.2 <1.20.0"
    assert guess_source_mc_versions(info) == ["1.19.2", "1.20.0"]


def test_non_mod_jar(tmp_path):
    jar = _make_jar(tmp_path, "not-a-mod.jar", {"readme.txt": "hi"})
    with pytest.raises(NotAModJar):
        inspect_jar(jar)


def test_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        inspect_jar(tmp_path / "does-not-exist.jar")
