import json
from unittest.mock import patch

import pytest

from modporter.fabric_mappings import NameTranslator, parse_tiny_v2
from modporter.scaffold import ScaffoldError, _build_gradle_text, scaffold_fabric_project

TRANSLATOR = NameTranslator(
    parse_tiny_v2("tiny\t2\t0\tintermediary\tnamed\nc\tnet/minecraft/class_1\tnet/minecraft/Foo\n")
)


@pytest.fixture
def source(tmp_path):
    src = tmp_path / "decompiled"
    files = {
        "a/Main.java": "class Main {}",
        "assets/x/lang.json": "{}",
        "META-INF/MANIFEST.MF": "old",
        "META-INF/MOD.SF": "signature",
        "META-INF/jars/lib.jar": "nested",
        "m.accesswidener": "accessWidener v2 intermediary\naccessible class net/minecraft/class_1\n",
        "fabric.mod.json": json.dumps(
            {
                "id": "mymod",
                "accessWidener": "m.accesswidener",
                "depends": {"minecraft": "1.16.x", "java": ">=8", "fabric": "*"},
            }
        ),
    }
    for name, text in files.items():
        path = src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return src


def _scaffold(tmp_path, source, **overrides):
    options = dict(
        mod_id="mymod",
        mod_version="1.0",
        minecraft_version="1.20.1",
        java_version=17,
        fabric_api_version="0.92.0+1.20.1",
        decompiled_source_dir=source,
        translator=TRANSLATOR,
    )
    with (
        patch("modporter.fabric_mappings.latest_yarn_build", return_value={"version": "Y"}),
        patch("modporter.scaffold.latest_stable_fabric_loader_version", return_value="L"),
        patch("modporter.scaffold.fetch_bytes", return_value=b"jar"),
    ):
        return scaffold_fabric_project(tmp_path / "out", **{**options, **overrides})


def test_sources_and_resources_are_sorted(tmp_path, source):
    main = _scaffold(tmp_path, source) / "src" / "main"
    assert (main / "java" / "a" / "Main.java").exists()
    assert (main / "resources" / "assets" / "x" / "lang.json").exists()
    assert (main / "resources" / "META-INF" / "jars" / "lib.jar").exists()
    # These describe the old jar and would break the new one.
    assert not (main / "resources" / "META-INF" / "MANIFEST.MF").exists()
    assert not (main / "resources" / "META-INF" / "MOD.SF").exists()


def test_metadata_declares_the_target(tmp_path, source):
    out = _scaffold(tmp_path, source)
    metadata = json.loads((out / "src/main/resources/fabric.mod.json").read_text(encoding="utf-8"))
    assert metadata["depends"] == {"minecraft": "1.20.1", "java": ">=17", "fabric": "*"}
    properties = (out / "gradle.properties").read_text(encoding="utf-8")
    assert "mod_version=1.0+mc1.20.1\n" in properties
    assert "java_version=17\n" in properties
    assert "access_widener=src/main/resources/m.accesswidener\n" in properties


@pytest.mark.parametrize("target, namespace", [("1.20.1", "named"), ("26.2", "official")])
def test_access_widener_namespace(tmp_path, source, target, namespace):
    out = _scaffold(tmp_path, source, minecraft_version=target)
    text = (out / "src/main/resources/m.accesswidener").read_text(encoding="utf-8")
    assert text == f"accessWidener\tv2\t{namespace}\naccessible class net/minecraft/Foo\n"


def test_build_script_for_obfuscated_and_unobfuscated_targets():
    old = _build_gradle_text(unobfuscated=False, access_widener=True, fabric_api=True)
    assert "id 'fabric-loom'" in old and "mappings " in old and "modImplementation" in old
    new = _build_gradle_text(unobfuscated=True, access_widener=False, fabric_api=False)
    assert "id 'net.fabricmc.fabric-loom'" in new
    assert "mappings " not in new and "modI" not in new and "fabric-api" not in new


def test_libraries_are_copied(tmp_path, source):
    lib = tmp_path / "other-mod.jar"
    lib.write_text("x")
    assert (_scaffold(tmp_path, source, libraries=[lib]) / "libs" / "other-mod.jar").exists()


# --- a mod jar is untrusted input -------------------------------------------


def test_jar_text_cannot_reach_the_build_script(tmp_path, source):
    evil = '1.0${"calc".execute()}\norg.gradle.jvmargs=-javaagent:evil.jar'
    out = _scaffold(tmp_path, source, mod_version=evil)
    assert "calc" not in (out / "build.gradle").read_text(encoding="utf-8")
    properties = (out / "gradle.properties").read_text(encoding="utf-8")
    assert "$" not in properties
    assert properties.count("org.gradle.jvmargs=-X") == 1
    assert "\norg.gradle.jvmargs=-javaagent" not in properties


@pytest.mark.parametrize("mod_id", ["../../etc", "a\'b", "x\ny", "UPPER", ""])
def test_bad_mod_ids_are_rejected(tmp_path, source, mod_id):
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, source, mod_id=mod_id)


@pytest.mark.parametrize("name", ["../outside.txt", 'x${"calc".execute()}.accesswidener', "gone"])
def test_bad_access_widener_paths_are_rejected(tmp_path, source, name):
    (tmp_path / "outside.txt").write_text("x")
    (source / "fabric.mod.json").write_text(json.dumps({"accessWidener": name}), encoding="utf-8")
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, source)
