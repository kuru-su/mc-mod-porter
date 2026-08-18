# mc-mod-porter

A **migration assistant** for porting compiled Minecraft mod `.jar`s between
Minecraft versions (same loader — Forge or Fabric).

## What this actually does (read this first)

Porting a mod between Minecraft versions is not a solved, fully-automatic
problem — Forge and Fabric's APIs change *shape* (not just names) across
version boundaries: registries get restructured, rendering/networking APIs
get replaced, world-height/data formats change, Java itself jumps major
versions at 1.17/1.18 and again around 1.20.5.

This tool automates what's genuinely mechanical and is explicit about the
rest:

- **Always automatic:** deobfuscating/decompiling the input jar, remapping
  symbols using published mapping diffs (Mojang official mappings for Forge,
  Yarn/Intermediary for Fabric), scaffolding a buildable Gradle project for
  the target version, attempting a real compile.
- **Automatic when a known rule exists:** a curated, growing rule-set of
  documented breaking API changes per version bracket (see `modporter/rules/`).
- **Reported, not silently patched:** anything the rules don't cover shows up
  as a compile error in a generated report, pointing at the exact file/line,
  instead of being papered over.

For small hops within one API era (e.g. 1.20.1 → 1.20.4) you can expect a
high automatic success rate. For big hops across era boundaries (e.g.
1.15 → 1.20) expect a partially-ported project plus a report — not a
finished jar — especially for mods this tool hasn't seen before.

**This is a personal-use tool.** Decompiling/modifying a third-party mod you
don't hold the source for is fine for your own private use, but redistributing
a modified jar is usually against the original mod's license — that's on you
to check per-mod, this tool doesn't handle distribution.

## Status

Early scaffolding. See task list / commits for current pipeline stage.

## Requirements

- Python 3.11+ (for stdlib `tomllib`)
- JDK 17 (targets 1.18–1.20.4) and/or JDK 21 (targets 1.20.5+) — see `docs/jdk-setup.md`
- Internet access (for mapping downloads and the target project's Gradle wrapper)

## Usage (once the pipeline is functional)

```bash
python -m modporter inspect path/to/mod.jar
python -m modporter port path/to/mod.jar --to 1.20.1 --loader forge
```

## Layout

```
modporter/        the tool itself (Python package)
  cli.py           entrypoint
  jarinfo.py       loader/version/modid detection (no network)
  mappings.py      fetch + diff official mappings
  decompile.py     Vineflower wrapper
  remap.py         tiny-remapper wrapper
  scaffold.py      generates target Gradle project
  rewrite.py       applies rules/ to decompiled source
  build.py         drives gradle, parses errors
  report.py        human-readable output
  rules/           curated per-version-bracket breaking-change rules
tools/             downloaded external jars (gitignored)
cache/             downloaded mapping data (gitignored)
work/              scratch space per port job (gitignored)
```
