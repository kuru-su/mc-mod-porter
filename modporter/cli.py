"""Command-line entrypoint for mc-mod-porter.

Usage:
    python -m modporter inspect path/to/mod.jar
    python -m modporter port path/to/mod.jar --to 1.16.5
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from modporter import ModPorterError, __version__
from modporter.build import BuildReport, compile_project
from modporter.decompile import decompile_jar
from modporter.fabric_mappings import NameTranslator
from modporter.jarinfo import guess_source_mc_versions, inspect_jar
from modporter.mappings import required_java_version
from modporter.mixins import MixinReport, finish_names
from modporter.remap import port_fabric_mod_source, target_minecraft_jar
from modporter.rewrite import apply_rules, fix_mixin_self_casts
from modporter.scaffold import MOD_ID_RE, latest_fabric_api_version_for, scaffold_fabric_project

WORK_DIR = "_work"
MAX_PRINTED_ERRORS = 30


def _cmd_inspect(args: argparse.Namespace) -> int:
    info = inspect_jar(args.jar)
    print(f"file:            {info.path.name}")
    print(f"loader:          {info.loader}")
    print(f"metadata source: {info.metadata_source}")
    print(f"class files:     {info.class_file_count}")
    print()
    for mod in info.mods:
        print(f"mod id:          {mod.mod_id}")
        print(f"  display name:  {mod.display_name}")
        print(f"  mod version:   {mod.version}")
        print(f"  mc version(s): {mod.minecraft_version_range}")
    versions = guess_source_mc_versions(info)
    if versions:
        print()
        print(f"parsed MC version numbers in range: {', '.join(versions)}")
    elif info.filename_version_hint:
        print()
        print(
            "note: mod metadata does not declare a minecraft version, "
            f"the filename suggests {info.filename_version_hint}"
        )
    else:
        print()
        print("note: neither metadata nor filename say which MC version this is for")
    return 0


def _prepare_output_dir(output_dir: Path, force: bool) -> None:
    """A port must start clean, or files of an earlier attempt end up in the
    new jar. But that folder may hold someone's hand-made fixes."""
    if not output_dir.exists() or not any(output_dir.iterdir()):
        return
    if not (output_dir / WORK_DIR).is_dir():
        raise ModPorterError(f"{output_dir} is not empty and was not made by this tool")
    if not force:
        raise ModPorterError(
            f"{output_dir} already holds a port. Use --force to redo it (this discards "
            "changes made there), or --output-dir for another place."
        )
    for name in (WORK_DIR, "src", "build", "libs"):
        shutil.rmtree(output_dir / name, ignore_errors=True)


def _write_report(path: Path, title: str, build: BuildReport, mixins: MixinReport | None) -> None:
    lines = [f"# {title}", "", build.summary_line(), ""]
    if mixins and mixins.unresolved:
        lines += [
            "## Mixin references missing in the target version",
            "",
            "The target has no member with this identity. It was removed, or its",
            "signature changed. The mod will likely crash until these are fixed.",
            "",
            *(f"- `{file}`: `{name}`" for file, name in mixins.unresolved),
            "",
        ]
    if build.errors:
        lines += ["## Compile errors", ""]
        lines += [f"- `{e.file}:{e.line}`: {e.message}" for e in build.errors]
    elif not build.succeeded:
        lines += ["## Gradle failure", "", "```", build.gradle_failure, "```"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _cmd_port(args: argparse.Namespace) -> int:
    jar_path = Path(args.jar)
    libraries = [Path(lib) for lib in args.lib]
    for path in libraries:
        if not path.is_file():
            raise ModPorterError(f"file not found: {path}")
    info = inspect_jar(jar_path)
    if info.loader != "fabric":
        raise ModPorterError(
            f"'port' only supports Fabric mods, and this jar is '{info.loader}'."
        )

    mod = info.primary
    if not MOD_ID_RE.fullmatch(mod.mod_id):
        raise ModPorterError(f"not a valid Fabric mod id: {mod.mod_id!r}")
    target = args.to
    java_version = required_java_version(target)
    output_dir = Path(args.output_dir or f"{mod.mod_id}-{target}-port")
    _prepare_output_dir(output_dir, args.force)
    work_dir = output_dir / WORK_DIR
    work_dir.mkdir(parents=True, exist_ok=True)

    print(f"porting {jar_path.name} ({mod.mod_id}) -> Fabric {target}, Java {java_version}")
    print(f"output: {output_dir}\n")

    print("[1/5] renaming symbols for the target version...")
    remap_report = port_fabric_mod_source(jar_path, target, output_path=work_dir / "remapped.jar")
    already_named = remap_report.output_jar == jar_path
    if already_named:
        print("      not needed, the mod already uses Mojang's names")
    else:
        print(f"      {remap_report.summary_line()}")

    print("[2/5] decompiling...")
    src_dir = decompile_jar(
        remap_report.output_jar, work_dir / "src", library=target_minecraft_jar(target)
    )
    print(f"      {sum(1 for _ in src_dir.rglob('*.java'))} .java files")

    print("[3/5] fixing Mixin names and known API changes...")
    translator = mixin_report = None
    if not already_named:
        translator = NameTranslator.for_target(target)
        mixin_report = finish_names(src_dir, translator)
        print(f"      mixins: {mixin_report.summary_line()}")
    print(f"      rules: {apply_rules(src_dir, target).summary_line()}")
    print(f"      mixin self-casts: {fix_mixin_self_casts(src_dir).summary_line()}")

    print("[4/5] creating the Gradle project...")
    fabric_api_version = latest_fabric_api_version_for(target)
    if fabric_api_version is None:
        print(f"      note: no Fabric API release for {target}, building without it")
    scaffold_fabric_project(
        output_dir,
        mod_id=mod.mod_id,
        mod_version=mod.version or "0",
        minecraft_version=target,
        java_version=java_version,
        fabric_api_version=fabric_api_version,
        decompiled_source_dir=src_dir,
        translator=translator,
        libraries=libraries,
        maven_group=args.maven_group or f"com.example.{mod.mod_id}",
    )

    print("[5/5] building (the first build for a version downloads a lot)...")
    build = compile_project(output_dir, java_version)
    (work_dir / "build.log").write_text(build.raw_output, encoding="utf-8")
    report_path = output_dir / "PORT_REPORT.md"
    _write_report(report_path, f"{mod.mod_id} -> Minecraft {target}", build, mixin_report)
    print(f"      {build.summary_line()}\n")

    missing = len(mixin_report.unresolved) if mixin_report else 0
    if missing:
        print(f"{missing} Mixin reference(s) don't exist in {target}: see {report_path}")
    if build.succeeded:
        print(f"jar: {build.jar}")
        print("It compiles. That is not proof that it works: test it in the game.")
        return 0

    for err in build.errors[:MAX_PRINTED_ERRORS]:
        print(f"  {err.file}:{err.line}: {err.message}")
    if len(build.errors) > MAX_PRINTED_ERRORS:
        print(f"  ... and {len(build.errors) - MAX_PRINTED_ERRORS} more")
    if not build.errors:
        print(build.gradle_failure)
    print(f"\nFix the code in {output_dir}, then run gradlew build there.")
    print(f"Full list: {report_path}")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="modporter")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="Identify loader/version info for a mod jar")
    p_inspect.add_argument("jar", help="Path to the mod .jar file")
    p_inspect.set_defaults(func=_cmd_inspect)

    p_port = sub.add_parser(
        "port", help="Port a Fabric mod jar to a different Minecraft version"
    )
    p_port.add_argument("jar", help="Path to the mod .jar file")
    p_port.add_argument("--to", required=True, help="Target Minecraft version, e.g. 1.16.5")
    p_port.add_argument("--maven-group", help="Gradle group id for the scaffolded project")
    p_port.add_argument("--output-dir", help="Where to scaffold the ported project")
    p_port.add_argument(
        "--lib",
        action="append",
        default=[],
        metavar="JAR",
        help="Another mod this one needs, in its version for the target (repeatable)",
    )
    p_port.add_argument(
        "--force", action="store_true", help="Redo a port, discarding changes in its output folder"
    )
    p_port.set_defaults(func=_cmd_port)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ModPorterError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
