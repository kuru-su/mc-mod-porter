"""Command-line entrypoint for mc-mod-porter.

Usage:
    python -m modporter inspect path/to/mod.jar
"""

from __future__ import annotations

import argparse
import sys

from modporter.jarinfo import NotAModJar, guess_source_mc_versions, inspect_jar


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="modporter")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="Identify loader/version info for a mod jar")
    p_inspect.add_argument("jar", help="Path to the mod .jar file")
    p_inspect.set_defaults(func=_cmd_inspect)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
