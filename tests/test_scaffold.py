from pathlib import Path

from modporter.fabric_mappings import TinyMappingSet
from modporter.scaffold import _build_gradle_text, scaffold_fabric_project


def test_build_gradle_without_access_widener_has_no_loom_block():
    text = _build_gradle_text(None)
    assert "loom {" not in text
    assert "accessWidenerPath" not in text


def test_build_gradle_with_access_widener_configures_loom_block():
    text = _build_gradle_text("mymod.accesswidener")
    assert "loom {" in text
    assert 'accessWidenerPath = file("src/main/resources/mymod.accesswidener")' in text


def test_build_gradle_always_has_core_sections():
    for aw in (None, "x.accesswidener"):
        text = _build_gradle_text(aw)
        assert "id 'fabric-loom'" in text
        assert "minecraft \"com.mojang:minecraft:" in text
        assert "mappings \"net.fabricmc:yarn:" in text


def test_build_gradle_raises_javac_error_cap():
    # javac's default -Xmaxerrs (100) hides how broken a large port really
    # is — found on a real mod where the true error count was truncated.
    text = _build_gradle_text(None)
    assert "-Xmaxerrs" in text


def test_scaffold_detects_access_widener_in_decompiled_source(tmp_path, monkeypatch):
    # Regression test for the real finding: an access widener present in
    # the decompiled source tree must end up referenced in build.gradle,
    # not just copied as an inert resource file (which was the original
    # bug — found because even a near-zero version hop failed to compile
    # without it).
    src_dir = tmp_path / "decompiled"
    src_dir.mkdir()
    (src_dir / "lithium.accesswidener").write_text("accessWidener\tv1\tintermediary\n", encoding="utf-8")
    (src_dir / "Example.java").write_text("package a; class Example {}", encoding="utf-8")

    # avoid real network calls for the mapping/loader lookups
    monkeypatch.setattr(
        "modporter.scaffold.fabric_mappings.latest_yarn_build",
        lambda *a, **k: {"version": "1.16.5+build.10"},
    )
    monkeypatch.setattr(
        "modporter.scaffold.latest_stable_fabric_loader_version", lambda *a, **k: "0.19.3"
    )
    monkeypatch.setattr("modporter.scaffold._write_gradle_wrapper", lambda *a, **k: None)
    monkeypatch.setattr(
        "modporter.scaffold.fabric_mappings.get_yarn_mapping",
        lambda *a, **k: TinyMappingSet(namespaces=["intermediary", "named"]),
    )

    project_dir = tmp_path / "project"
    scaffold_fabric_project(
        project_dir,
        mod_id="lithium",
        minecraft_version="1.16.5",
        fabric_api_version="0.42.0+1.16",
        decompiled_source_dir=src_dir,
    )

    build_gradle = (project_dir / "build.gradle").read_text(encoding="utf-8")
    assert "accessWidenerPath" in build_gradle
    assert "lithium.accesswidener" in build_gradle

    aw_path = project_dir / "src" / "main" / "resources" / "lithium.accesswidener"
    assert aw_path.exists()
    # Regression test for the *second* real finding: the copied file must
    # actually be translated to "named" namespace, not just present —
    # Loom rejects an intermediary-namespace accessWidenerPath with
    # "Namespace mismatch, expected named got intermediary".
    assert aw_path.read_text(encoding="utf-8").startswith("accessWidener\tv1\tnamed")


def test_scaffold_without_access_widener_omits_loom_block(tmp_path, monkeypatch):
    src_dir = tmp_path / "decompiled"
    src_dir.mkdir()
    (src_dir / "Example.java").write_text("package a; class Example {}", encoding="utf-8")

    monkeypatch.setattr(
        "modporter.scaffold.fabric_mappings.latest_yarn_build",
        lambda *a, **k: {"version": "1.16.5+build.10"},
    )
    monkeypatch.setattr(
        "modporter.scaffold.latest_stable_fabric_loader_version", lambda *a, **k: "0.19.3"
    )
    monkeypatch.setattr("modporter.scaffold._write_gradle_wrapper", lambda *a, **k: None)

    project_dir = tmp_path / "project"
    scaffold_fabric_project(
        project_dir,
        mod_id="mymod",
        minecraft_version="1.16.5",
        fabric_api_version="0.42.0+1.16",
        decompiled_source_dir=src_dir,
    )

    build_gradle = (project_dir / "build.gradle").read_text(encoding="utf-8")
    assert "accessWidenerPath" not in build_gradle
