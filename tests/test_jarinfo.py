import json
import zipfile
from pathlib import Path

import pytest

from modporter.jarinfo import (
    NotAModJar,
    guess_source_mc_versions,
    guess_version_from_filename,
    inspect_jar,
)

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


# Real-world case: AppleSkin's mods.toml (as of 1.0.14) declares no
# [[dependencies.appleskin]] block at all, so there's no MC version range to
# parse — the tool must fall back to the filename convention instead of
# reporting nothing.
NO_MC_DEP_FORGE_TOML = """
modLoader="javafml"
loaderVersion="[29,)"

[[mods]]
modId="appleskin"
version="1.0.14"
displayName="AppleSkin"
authors="squeek"
description="Adds various food-related HUD improvements"
"""


def test_forge_jar_without_declared_mc_version_falls_back_to_filename(tmp_path):
    jar = _make_jar(
        tmp_path,
        "AppleSkin-mc1.15.2-forge-1.0.14.jar",
        {"META-INF/mods.toml": NO_MC_DEP_FORGE_TOML},
    )
    info = inspect_jar(jar)
    assert info.declared_mc_version is None
    assert guess_source_mc_versions(info) == []
    assert info.filename_version_hint == "1.15.2"


@pytest.mark.parametrize(
    "filename,expected",
    [
        ("AppleSkin-mc1.15.2-forge-1.0.14.jar", "1.15.2"),
        ("examplemod-1.20.1-fabric-2.3.jar", "1.20.1"),
        ("mouse-tweaks-2.21-mc1.19.jar", "1.19"),
        ("some-library-3.4.5.jar", None),  # mod's own version, not an MC version
    ],
)
def test_guess_version_from_filename(filename, expected):
    assert guess_version_from_filename(filename) == expected
