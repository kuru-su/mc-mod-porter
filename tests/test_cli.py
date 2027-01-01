import zipfile
from unittest.mock import patch

import pytest

from modporter import ModPorterError
from modporter.cli import _prepare_output_dir, main

FORGE_MODS_TOML = """
modLoader="javafml"
loaderVersion="[31,)"

[[mods]]
modId="examplemod"
version="1.2.3"
displayName="Example Mod"
"""


def _make_forge_jar(tmp_path):
    jar_path = tmp_path / "forge-example.jar"
    with zipfile.ZipFile(jar_path, "w") as zf:
        zf.writestr("META-INF/mods.toml", FORGE_MODS_TOML)
    return jar_path


def test_port_rejects_non_fabric_loader(tmp_path, capsys):
    jar = _make_forge_jar(tmp_path)
    exit_code = main(["port", str(jar), "--to", "1.16.5"])
    assert exit_code == 1
    captured = capsys.readouterr()
    assert "only supports Fabric" in captured.err


def test_port_rejects_missing_file(capsys):
    exit_code = main(["port", "does-not-exist.jar", "--to", "1.16.5"])
    assert exit_code == 1
    captured = capsys.readouterr()
    assert "error" in captured.err.lower()


def test_unreadable_jar_is_a_readable_error(tmp_path, capsys):
    jar = tmp_path / "broken.jar"
    jar.write_bytes(b"not a zip")
    assert main(["inspect", str(jar)]) == 1
    assert "error: broken.jar" in capsys.readouterr().err


def test_bad_target_version_is_a_readable_error(tmp_path, capsys):
    jar = tmp_path / "mod.jar"
    with zipfile.ZipFile(jar, "w") as zf:
        zf.writestr("fabric.mod.json", '{"id": "mymod", "version": "1"}')
    with patch("modporter.mappings.get_version_manifest", return_value={"versions": []}):
        assert main(["port", str(jar), "--to", "1.99"]) == 1
    assert "not a known Minecraft version" in capsys.readouterr().err


def test_output_folder_protection(tmp_path):
    fresh = tmp_path / "fresh"
    _prepare_output_dir(fresh, force=False)

    foreign = tmp_path / "foreign"
    (foreign / "src").mkdir(parents=True)
    with pytest.raises(ModPorterError):
        _prepare_output_dir(foreign, force=True)
    assert (foreign / "src").exists()

    earlier = tmp_path / "earlier"
    (earlier / "_work").mkdir(parents=True)
    (earlier / "src").mkdir()
    (earlier / "notes.txt").write_text("mine")
    with pytest.raises(ModPorterError, match="--force"):
        _prepare_output_dir(earlier, force=False)
    _prepare_output_dir(earlier, force=True)
    assert [p.name for p in earlier.iterdir()] == ["notes.txt"]


def test_inspect_still_works(tmp_path, capsys):
    jar = _make_forge_jar(tmp_path)
    exit_code = main(["inspect", str(jar)])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "examplemod" in captured.out


def test_no_command_shows_usage(capsys):
    try:
        main([])
        assert False, "should have raised SystemExit for missing required subcommand"
    except SystemExit:
        pass
