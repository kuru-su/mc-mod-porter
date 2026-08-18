"""Command-line entrypoint for mc-mod-porter.

Usage:
    python -m modporter inspect path/to/mod.jar
    python -m modporter port path/to/mod.jar --to 1.16.5
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from modporter.build import BuildToolingUnavailable, compile_project
from modporter.decompile import DecompileError, DecompilerUnavailable, decompile_jar
from modporter.jarinfo import NotAModJar, guess_source_mc_versions, inspect_jar
from modporter.remap import RemapError, port_fabric_mod_source
from modporter.rewrite import apply_rules, fix_mixin_self_casts
from modporter.scaffold import FabricApiVersionUnavailable, latest_fabric_api_version_for, scaffold_fabric_project


def _cmd_inspect(args: argparse.Namespace) -> int:
    try:
        info = inspect_jar(args.jar)
    except FileNotFoundError:
        print(f"error: file not found: {args.jar}", file=sys.stderr)
        return 1
    except NotAModJar as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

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
            f"note: mod metadata does not declare a minecraft version "
            f"(common for older/simple mods) — filename suggests "
            f"{info.filename_version_hint}, but confirm with --from-version "
            f"when porting."
        )
    else:
        print()
        print(
            "warning: could not determine the source MC version from metadata "
            "or filename — you'll need to pass --from-version explicitly when porting."
        )
    return 0


def _cmd_port(args: argparse.Namespace) -> int:
    jar_path = Path(args.jar)
    try:
        info = inspect_jar(jar_path)
    except (FileNotFoundError, NotAModJar) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    if info.loader != "fabric":
        print(
            f"error: 'port' currently only supports Fabric mods (this jar is "
            f"'{info.loader}'). Forge's pipeline was validated manually but "
            "isn't wired up as real code yet — see README.",
            file=sys.stderr,
        )
        return 1

    mod_id = info.primary.mod_id if info.primary else jar_path.stem
    maven_group = args.maven_group or f"com.example.{mod_id}"
    output_dir = Path(args.output_dir) if args.output_dir else Path(f"{mod_id}-{args.to}-port")

    print(f"porting {jar_path.name} ({mod_id}) -> Fabric {args.to}")
    print(f"output: {output_dir}")
    print()

    print("[1/5] remapping to target Yarn names...")
    try:
        remap_report = port_fabric_mod_source(
            jar_path, args.to, output_path=output_dir / "_work" / "remapped.jar"
        )
    except RemapError as e:
        print(f"error: remap failed: {e}", file=sys.stderr)
        return 1
    print(f"      {remap_report.summary_line()}")
    if remap_report.unresolved_symbols:
        print(
            f"      note: {len(remap_report.unresolved_symbols)} symbol(s) left "
            "unresolved — often expected for Mixin @Shadow members (see README)"
        )

    print("[2/5] decompiling...")
    try:
        src_dir = decompile_jar(remap_report.output_jar, output_dir / "_work" / "src")
    except (DecompilerUnavailable, DecompileError) as e:
        print(f"error: decompile failed: {e}", file=sys.stderr)
        return 1
    java_file_count = sum(1 for _ in src_dir.rglob("*.java"))
    print(f"      {java_file_count} .java files")

    print("[3/5] applying known breaking-change fixes...")
    rewrite_report = apply_rules(src_dir)
    print(f"      rules: {rewrite_report.summary_line()}")
    cast_report = fix_mixin_self_casts(src_dir)
    print(f"      mixin self-casts: {cast_report.summary_line()}")

    print("[4/5] scaffolding target project...")
    try:
        fabric_api_version = latest_fabric_api_version_for(args.to)
    except FabricApiVersionUnavailable as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    scaffold_fabric_project(
        output_dir,
        mod_id=mod_id,
        minecraft_version=args.to,
        fabric_api_version=fabric_api_version,
        decompiled_source_dir=src_dir,
        maven_group=maven_group,
    )
    print(f"      scaffolded at {output_dir}")

    print("[5/5] attempting compile...")
    try:
        build_report = compile_project(output_dir)
    except BuildToolingUnavailable as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"      {build_report.summary_line()}")

    if not build_report.succeeded:
        print()
        print(f"compile errors ({len(build_report.errors)}):")
        for err in build_report.errors[:30]:
            print(f"  {err.file}:{err.line}: {err.message}")
        if len(build_report.errors) > 30:
            print(f"  ... and {len(build_report.errors) - 30} more")
        print()
        print(f"project left at {output_dir} for manual fixes.")
        return 1

    print()
    print(f"success — project at {output_dir}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="modporter")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="Identify loader/version info for a mod jar")
    p_inspect.add_argument("jar", help="Path to the mod .jar file")
    p_inspect.set_defaults(func=_cmd_inspect)

    p_port = sub.add_parser(
        "port", help="Port a Fabric mod jar to a different Minecraft version (Forge: not yet)"
    )
    p_port.add_argument("jar", help="Path to the mod .jar file")
    p_port.add_argument("--to", required=True, help="Target Minecraft version, e.g. 1.16.5")
    p_port.add_argument("--maven-group", help="Gradle group id for the scaffolded project")
    p_port.add_argument("--output-dir", help="Where to scaffold the ported project")
    p_port.set_defaults(func=_cmd_port)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
