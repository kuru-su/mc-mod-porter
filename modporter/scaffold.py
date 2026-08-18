"""Generates a buildable Fabric Loom Gradle project for a target Minecraft
version, and populates it with already-decompiled mod source.

Design choice worth stating: we don't try to replicate whatever Fabric Loom
version was current when the target MC version was current (e.g. AppleSkin's
real 1.16.5 branch pins Loom 0.7-SNAPSHOT and Gradle 7.0.2, both too old for
a modern JDK 17 to run). Loom is generally backward-compatible about which
Minecraft version it can *target*, so we instead pin a recent, currently
maintained Loom + Gradle combination and let it build against whatever old
Minecraft version we need — validate that assumption on the specific target
before trusting it blindly for far-out version brackets.

The Gradle wrapper jar is fetched straight from Gradle's own official repo
(github.com/gradle/gradle) rather than reimplementing the bootstrap logic or
depending on some third-party project's checked-in copy — it's small and
effectively version-agnostic (it just downloads whatever real distribution
gradle-wrapper.properties points at).
"""

from __future__ import annotations

import shutil
from pathlib import Path
from urllib.parse import quote

from modporter import fabric_mappings, mappings
from modporter.net import fetch_bytes, fetch_json

FABRIC_LOOM_VERSION = "1.17.19"
# Loom 1.17.x requires Gradle's plugin API version 9.5.0+ (found by trial:
# Gradle 8.10.2 failed variant resolution asking for exactly that). Pin a
# Gradle 9.x release rather than always tracking "latest", so a future
# Gradle release doesn't silently change what gets built.
GRADLE_VERSION = "9.7.0"
GRADLE_WRAPPER_JAR_URL = (
    f"https://raw.githubusercontent.com/gradle/gradle/v{GRADLE_VERSION}"
    "/gradle/wrapper/gradle-wrapper.jar"
)

LOADER_VERSIONS_URL = "https://meta.fabricmc.net/v2/versions/loader"


def latest_stable_fabric_loader_version(cache_dir: Path = mappings.DEFAULT_CACHE_DIR) -> str:
    data = fetch_json(LOADER_VERSIONS_URL, cache_dir / "fabric" / "loader-versions.json")
    stable = [v for v in data if v.get("stable")]
    chosen = stable[0] if stable else data[0]
    return chosen["version"]


class FabricApiVersionUnavailable(Exception):
    """Raised when Modrinth has no fabric-api release for the target
    version. Not every mod needs fabric-api at all — callers that know
    their mod doesn't (see remap.py's Mixin/import-scanning territory for
    how you'd check) can skip calling this and pass None/"" through."""


def latest_fabric_api_version_for(
    minecraft_version_id: str, cache_dir: Path = mappings.DEFAULT_CACHE_DIR
) -> str:
    """Looks up a fabric-api release compatible with the target MC version
    via Modrinth's public API (fabric-api isn't part of FabricMC's own meta
    API — it's versioned/distributed like any other mod). Returns the
    newest matching release's version string, e.g. '0.42.0+1.16'."""
    game_versions_param = quote(f'["{minecraft_version_id}"]')
    loaders_param = quote('["fabric"]')
    url = (
        "https://api.modrinth.com/v2/project/fabric-api/version"
        f"?game_versions={game_versions_param}&loaders={loaders_param}"
    )
    cache_path = cache_dir / "fabric" / f"fabric-api-versions-{minecraft_version_id}.json"
    data = fetch_json(url, cache_path)
    if not data:
        raise FabricApiVersionUnavailable(
            f"No fabric-api release found for Minecraft {minecraft_version_id} on Modrinth. "
            "If the mod doesn't actually need fabric-api, scaffold without it."
        )
    return data[0]["version_number"]


def _write_gradle_wrapper(project_dir: Path, cache_dir: Path) -> None:
    wrapper_dir = project_dir / "gradle" / "wrapper"
    wrapper_dir.mkdir(parents=True, exist_ok=True)

    jar_cache = cache_dir / "gradle-wrapper" / f"gradle-wrapper-{GRADLE_VERSION}.jar"
    data = fetch_bytes(GRADLE_WRAPPER_JAR_URL, jar_cache)
    (wrapper_dir / "gradle-wrapper.jar").write_bytes(data)

    (wrapper_dir / "gradle-wrapper.properties").write_text(
        "distributionBase=GRADLE_USER_HOME\n"
        "distributionPath=wrapper/dists\n"
        f"distributionUrl=https\\://services.gradle.org/distributions/gradle-{GRADLE_VERSION}-bin.zip\n"
        "zipStoreBase=GRADLE_USER_HOME\n"
        "zipStorePath=wrapper/dists\n",
        encoding="utf-8",
    )

    # Standard gradlew/gradlew.bat launcher scripts are stable, unversioned
    # boilerplate (they just locate+run gradle-wrapper.jar) — no need to
    # fetch them from anywhere, we can write the well-known contents
    # directly. Kept minimal/POSIX+cmd compatible rather than the full
    # upstream script for clarity; functionally equivalent for our purposes.
    (project_dir / "gradlew.bat").write_text(_GRADLEW_BAT, encoding="utf-8")
    (project_dir / "gradlew").write_text(_GRADLEW_SH, encoding="utf-8")


_GRADLEW_BAT = """@rem Minimal gradlew launcher (see gradle/wrapper/gradle-wrapper.jar)
@echo off
set DIR=%~dp0
"%JAVA_HOME%\\bin\\java.exe" -cp "%DIR%gradle\\wrapper\\gradle-wrapper.jar" org.gradle.wrapper.GradleWrapperMain %*
"""

_GRADLEW_SH = """#!/bin/sh
DIR="$(cd "$(dirname "$0")" && pwd)"
exec "${JAVA_HOME:-}/bin/java" -cp "$DIR/gradle/wrapper/gradle-wrapper.jar" org.gradle.wrapper.GradleWrapperMain "$@"
"""


def scaffold_fabric_project(
    project_dir: Path,
    mod_id: str,
    minecraft_version: str,
    fabric_api_version: str,
    decompiled_source_dir: Path,
    cache_dir: Path = mappings.DEFAULT_CACHE_DIR,
    maven_group: str = "com.example",
) -> Path:
    """Builds a fresh Fabric Loom project at project_dir targeting
    minecraft_version, with decompiled_source_dir's .java files and
    resources copied in. Returns project_dir.

    decompiled_source_dir is expected to be Vineflower's raw output shape:
    a tree with .java files alongside the jar's original non-class
    resources (fabric.mod.json, mixins json, assets/, etc) — see
    decompile.py. We sort those into src/main/java vs src/main/resources
    ourselves since Vineflower doesn't know about that distinction.
    """
    project_dir = Path(project_dir)
    project_dir.mkdir(parents=True, exist_ok=True)

    yarn_build = fabric_mappings.latest_yarn_build(minecraft_version, cache_dir)
    loader_version = latest_stable_fabric_loader_version(cache_dir)

    (project_dir / "gradle.properties").write_text(
        "org.gradle.jvmargs=-Xmx2G\n"
        "\n"
        f"minecraft_version={minecraft_version}\n"
        f"yarn_mappings={yarn_build['version']}\n"
        f"loader_version={loader_version}\n"
        f"fabric_version={fabric_api_version}\n"
        "\n"
        f"maven_group={maven_group}\n"
        f"archives_base_name={mod_id}\n",
        encoding="utf-8",
    )

    (project_dir / "settings.gradle").write_text(
        "pluginManagement {\n"
        "\trepositories {\n"
        "\t\tmaven { url = 'https://maven.fabricmc.net/' }\n"
        "\t\tgradlePluginPortal()\n"
        "\t}\n"
        "}\n",
        encoding="utf-8",
    )

    # Mods that poke deep into vanilla internals (Lithium is the case that
    # found this) ship an "access widener" file — declared in their
    # fabric.mod.json's "accessWidener" field — that Loom applies to widen
    # specific vanilla classes/members' visibility for the *dev-time* jar.
    # Without wiring this in, plain javac correctly rejects code that
    # references now-inaccessible internals, which looks exactly like a
    # cross-version breaking change but isn't one — verified by hitting
    # this on a hop with almost no real version gap (1.16.5 -> 1.16.4).
    access_widener_files = list(Path(decompiled_source_dir).glob("*.accesswidener"))
    access_widener_name = access_widener_files[0].name if access_widener_files else None

    (project_dir / "build.gradle").write_text(
        _build_gradle_text(access_widener_name), encoding="utf-8"
    )

    _write_gradle_wrapper(project_dir, cache_dir)
    _populate_sources(project_dir, decompiled_source_dir)

    if access_widener_name:
        # accessWidenerPath must be "named"-namespace (see the comment
        # above) — the copy _populate_sources just placed is still whatever
        # namespace it shipped in (normally "intermediary"), so translate
        # it in place using the target version's own Yarn mapping.
        aw_path = project_dir / "src" / "main" / "resources" / access_widener_name
        target_yarn = fabric_mappings.get_yarn_mapping(minecraft_version, cache_dir)
        aw_path.write_text(
            fabric_mappings.remap_access_widener(aw_path.read_text(encoding="utf-8"), target_yarn),
            encoding="utf-8",
        )

    return project_dir


def _build_gradle_text(access_widener_name: str | None) -> str:
    loom_block = (
        f'loom {{\n\taccessWidenerPath = file("src/main/resources/{access_widener_name}")\n}}\n\n'
        if access_widener_name
        else ""
    )
    return f"""\
plugins {{
\tid 'fabric-loom' version '{FABRIC_LOOM_VERSION}'
}}

java {{
\tsourceCompatibility = JavaVersion.VERSION_1_8
\ttargetCompatibility = JavaVersion.VERSION_1_8
}}

group = project.maven_group
version = project.minecraft_version

base {{
\tarchivesName = project.archives_base_name
}}

{loom_block}repositories {{
\tmavenCentral()
}}

dependencies {{
\tminecraft "com.mojang:minecraft:${{project.minecraft_version}}"
\tmappings "net.fabricmc:yarn:${{project.yarn_mappings}}:v2"
\tmodImplementation "net.fabricmc:fabric-loader:${{project.loader_version}}"
\tmodImplementation "net.fabricmc.fabric-api:fabric-api:${{project.fabric_version}}"
}}

tasks.withType(JavaCompile).configureEach {{
\tit.options.encoding = "UTF-8"
\t// javac's default -Xmaxerrs is 100 — too low for a badly-broken port to
\t// show its true scope, found by hitting exactly that cap on a real mod.
\tit.options.compilerArgs << "-Xmaxerrs" << "10000"
}}
"""


def _populate_sources(project_dir: Path, decompiled_source_dir: Path) -> None:
    java_dir = project_dir / "src" / "main" / "java"
    resources_dir = project_dir / "src" / "main" / "resources"
    java_dir.mkdir(parents=True, exist_ok=True)
    resources_dir.mkdir(parents=True, exist_ok=True)

    decompiled_source_dir = Path(decompiled_source_dir)
    for src_path in decompiled_source_dir.rglob("*"):
        if src_path.is_dir():
            continue
        rel = src_path.relative_to(decompiled_source_dir)
        dest_root = java_dir if src_path.suffix == ".java" else resources_dir
        dest_path = dest_root / rel
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dest_path)
