"""Generates a buildable Fabric Loom Gradle project for a target Minecraft
version, and populates it with already-decompiled mod source.

We don't replicate whatever Loom version was current for the target: Loom can
target old Minecraft versions, so one recent, pinned Loom + Gradle pair builds
all of them.

Everything that comes out of the mod jar is untrusted. It only reaches the
generated build through checked values in gradle.properties, never as text in
build.gradle, because Gradle scripts execute code.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from urllib.parse import quote

from modporter import ModPorterError, fabric_mappings, mappings
from modporter.mixins import read_mod_json, write_mod_json
from modporter.net import LISTING_MAX_AGE, fetch_bytes, fetch_json

FABRIC_LOOM_VERSION = "1.20.2"
GRADLE_VERSION = "9.9.4"
GRADLE_DISTRIBUTION_SHA256 = "b2e9488498a2495d12f499d55c9a16fc48b1961ef051d384e13276e333de9f9b"
GRADLE_WRAPPER_JAR_URL = (
    f"https://raw.githubusercontent.com/gradle/gradle/v{GRADLE_VERSION}"
    "/gradle/wrapper/gradle-wrapper.jar"
)
GRADLE_WRAPPER_JAR_SHA256 = "621008afc4f5d59357fcf06ffa644dd5aade5e091bdc363742710445f73cdaf8"

LOADER_VERSIONS_URL = "https://meta.fabricmc.net/v2/versions/loader"

# Fabric's own rule for mod ids. Checked because the id ends up in paths.
MOD_ID_RE = re.compile(r"[a-z][a-z0-9-_]{1,63}")


class ScaffoldError(ModPorterError):
    """Raised when the jar's contents can't be turned into a safe project."""


def latest_stable_fabric_loader_version(cache_dir: Path = mappings.DEFAULT_CACHE_DIR) -> str:
    data = fetch_json(
        LOADER_VERSIONS_URL,
        cache_dir / "fabric" / "loader-versions.json",
        max_age=LISTING_MAX_AGE,
    )
    stable = [v for v in data if v.get("stable")]
    return (stable or data)[0]["version"]


def latest_fabric_api_version_for(
    minecraft_version_id: str, cache_dir: Path = mappings.DEFAULT_CACHE_DIR
) -> str | None:
    """Newest fabric-api version for the target, e.g. '0.42.0+1.16', from
    Modrinth's public API. None if there is none: not every mod needs it."""
    game_versions = quote(f'["{minecraft_version_id}"]')
    loaders = quote('["fabric"]')
    data = fetch_json(
        "https://api.modrinth.com/v2/project/fabric-api/version"
        f"?game_versions={game_versions}&loaders={loaders}",
        cache_dir / "fabric" / f"fabric-api-versions-{minecraft_version_id}.json",
        max_age=LISTING_MAX_AGE,
    )
    releases = [v for v in data if v.get("version_type") == "release"]
    return (releases or data)[0]["version_number"] if data else None


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_gradle_wrapper(project_dir: Path, cache_dir: Path) -> None:
    wrapper_dir = project_dir / "gradle" / "wrapper"
    wrapper_dir.mkdir(parents=True, exist_ok=True)
    jar_cache = cache_dir / "gradle-wrapper" / f"gradle-wrapper-{GRADLE_VERSION}.jar"
    data = fetch_bytes(GRADLE_WRAPPER_JAR_URL, jar_cache, checksum=GRADLE_WRAPPER_JAR_SHA256)
    (wrapper_dir / "gradle-wrapper.jar").write_bytes(data)
    _write(
        wrapper_dir / "gradle-wrapper.properties",
        "distributionBase=GRADLE_USER_HOME\n"
        "distributionPath=wrapper/dists\n"
        f"distributionSha256Sum={GRADLE_DISTRIBUTION_SHA256}\n"
        f"distributionUrl=https\\://services.gradle.org/distributions/gradle-{GRADLE_VERSION}-bin.zip\n"
        "zipStoreBase=GRADLE_USER_HOME\n"
        "zipStorePath=wrapper/dists\n",
    )
    _write(project_dir / "gradlew.bat", _GRADLEW_BAT)
    _write(project_dir / "gradlew", _GRADLEW_SH)
    (project_dir / "gradlew").chmod(0o755)


_GRADLEW_BAT = """@rem Minimal gradlew launcher (see gradle/wrapper/gradle-wrapper.jar)
@echo off
set JAVA=java
if defined JAVA_HOME set JAVA=%JAVA_HOME%\\bin\\java.exe
"%JAVA%" -cp "%~dp0gradle\\wrapper\\gradle-wrapper.jar" org.gradle.wrapper.GradleWrapperMain %*
"""

_GRADLEW_SH = """#!/bin/sh
DIR="$(cd "$(dirname "$0")" && pwd)"
JAVA="${JAVA_HOME:+$JAVA_HOME/bin/}java"
exec "$JAVA" -cp "$DIR/gradle/wrapper/gradle-wrapper.jar" org.gradle.wrapper.GradleWrapperMain "$@"
"""


def _build_gradle_text(*, unobfuscated: bool, access_widener: bool, fabric_api: bool) -> str:
    # 26.1+ needs no remapping, which is a separate Loom plugin id without
    # mappings and without the mod* dependency configurations.
    plugin = "net.fabricmc.fabric-loom" if unobfuscated else "fabric-loom"
    implementation = "implementation" if unobfuscated else "modImplementation"
    compile_only = "compileOnly" if unobfuscated else "modCompileOnly"

    loom = []
    if access_widener:
        loom.append("\taccessWidenerPath = file(project.access_widener)")
    if not unobfuscated:
        # mixins.py already wrote real names into the annotations; let Loom
        # remap those directly instead of generating a refmap.
        loom.append("\tmixin.useLegacyMixinAp = false")

    dependencies = ['\tminecraft "com.mojang:minecraft:${project.minecraft_version}"']
    if not unobfuscated:
        dependencies.append('\tmappings "net.fabricmc:yarn:${project.yarn_mappings}:v2"')
    dependencies.append(f'\t{implementation} "net.fabricmc:fabric-loader:${{project.loader_version}}"')
    if fabric_api:
        dependencies.append(
            f'\t{implementation} "net.fabricmc.fabric-api:fabric-api:${{project.fabric_version}}"'
        )
    dependencies += [
        "\t// Libraries bundled inside the original jar, and other mods it needs (--lib).",
        f'\t{compile_only} fileTree(dir: "src/main/resources/META-INF/jars", include: "*.jar")',
        f'\t{compile_only} fileTree(dir: "libs", include: "*.jar")',
    ]

    blocks = [
        f"plugins {{\n\tid '{plugin}' version '{FABRIC_LOOM_VERSION}'\n}}",
        "group = project.maven_group\nversion = project.mod_version",
        "base {\n\tarchivesName = project.archives_base_name\n}",
        "repositories {\n\tmavenCentral()\n}",
        "dependencies {\n" + "\n".join(dependencies) + "\n}",
        "tasks.withType(JavaCompile).configureEach {\n"
        '\toptions.encoding = "UTF-8"\n'
        "\toptions.release = project.java_version as int\n"
        "\t// javac stops at 100 errors by default, hiding how big a port is.\n"
        '\toptions.compilerArgs += ["-Xmaxerrs", "10000"]\n'
        "}",
    ]
    if loom:
        blocks.insert(3, "loom {\n" + "\n".join(loom) + "\n}")
    return "\n\n".join(blocks) + "\n"


def _populate_sources(project_dir: Path, decompiled_source_dir: Path) -> Path:
    """Sorts Vineflower's mixed output into src/main/java and
    src/main/resources. Returns the resources folder."""
    java_dir = project_dir / "src" / "main" / "java"
    resources_dir = project_dir / "src" / "main" / "resources"
    java_dir.mkdir(parents=True, exist_ok=True)
    resources_dir.mkdir(parents=True, exist_ok=True)

    for src_path in decompiled_source_dir.rglob("*"):
        rel = src_path.relative_to(decompiled_source_dir)
        # The old manifest and signatures describe the old jar's contents.
        if src_path.is_dir() or re.fullmatch(
            r"META-INF/(MANIFEST\.MF|[^/]+\.(SF|RSA|DSA|EC))", rel.as_posix()
        ):
            continue
        dest = (java_dir if src_path.suffix == ".java" else resources_dir) / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dest)
    return resources_dir


def _access_widener_path(metadata: dict, resources_dir: Path) -> Path | None:
    name = metadata.get("accessWidener")
    if not name:
        return None
    path = resources_dir / name
    if (
        not re.fullmatch(r"[\w./-]+", name)
        or not path.resolve().is_relative_to(resources_dir.resolve())
        or not path.is_file()
    ):
        raise ScaffoldError(f"fabric.mod.json names an invalid access widener: {name!r}")
    return path


def scaffold_fabric_project(
    project_dir: Path,
    *,
    mod_id: str,
    mod_version: str,
    minecraft_version: str,
    java_version: int,
    fabric_api_version: str | None,
    decompiled_source_dir: Path,
    translator: fabric_mappings.NameTranslator | None,
    libraries: list[Path] = (),
    cache_dir: Path = mappings.DEFAULT_CACHE_DIR,
    maven_group: str = "com.example",
) -> Path:
    """Builds a fresh Fabric Loom project at project_dir. decompiled_source_dir
    is Vineflower's raw output: .java files next to the jar's other files.
    translator is None for a mod that already uses the target's names."""
    if not MOD_ID_RE.fullmatch(mod_id):
        raise ScaffoldError(f"not a valid Fabric mod id: {mod_id!r}")
    project_dir = Path(project_dir)
    unobfuscated = mappings.is_unobfuscated(minecraft_version)

    resources_dir = _populate_sources(project_dir, Path(decompiled_source_dir))

    metadata_path = resources_dir / "fabric.mod.json"
    metadata = read_mod_json(metadata_path)
    access_widener = _access_widener_path(metadata, resources_dir)
    if access_widener and translator:
        text = access_widener.read_text(encoding="utf-8")
        namespace = "official" if unobfuscated else "named"
        _write(access_widener, fabric_mappings.remap_access_widener(text, translator, namespace))

    # Fabric Loader refuses to load a mod whose declared version doesn't match.
    depends = metadata.setdefault("depends", {})
    depends["minecraft"] = minecraft_version
    if "java" in depends:
        depends["java"] = f">={java_version}"
    write_mod_json(metadata_path, metadata)

    properties = {
        "org.gradle.jvmargs": "-Xmx2G -Duser.language=en",
        "minecraft_version": minecraft_version,
        "loader_version": latest_stable_fabric_loader_version(cache_dir),
        "java_version": java_version,
        "mod_version": re.sub(r"[^\w.+-]", "_", f"{mod_version}+mc{minecraft_version}"),
        "maven_group": maven_group,
        "archives_base_name": mod_id,
    }
    if not unobfuscated:
        build = fabric_mappings.latest_yarn_build(minecraft_version, cache_dir)
        properties["yarn_mappings"] = build["version"]
    if fabric_api_version:
        properties["fabric_version"] = fabric_api_version
    if access_widener:
        properties["access_widener"] = access_widener.relative_to(project_dir).as_posix()
    _write(
        project_dir / "gradle.properties", "".join(f"{k}={v}\n" for k, v in properties.items())
    )

    _write(
        project_dir / "settings.gradle",
        "pluginManagement {\n"
        "\trepositories {\n"
        "\t\tmaven { url = 'https://maven.fabricmc.net/' }\n"
        "\t\tmavenCentral()\n"
        "\t\tgradlePluginPortal()\n"
        "\t}\n"
        "}\n"
        f"\nrootProject.name = '{mod_id}'\n",
    )
    _write(
        project_dir / "build.gradle",
        _build_gradle_text(
            unobfuscated=unobfuscated,
            access_widener=access_widener is not None,
            fabric_api=fabric_api_version is not None,
        ),
    )
    for library in libraries:
        (project_dir / "libs").mkdir(exist_ok=True)
        shutil.copy2(library, project_dir / "libs")
    _write_gradle_wrapper(project_dir, cache_dir)
    return project_dir
