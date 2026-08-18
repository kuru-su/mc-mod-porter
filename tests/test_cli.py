import zipfile

from modporter.cli import main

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
