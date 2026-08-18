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
  symbols using published mapping diffs (Mojang official + SRG for Forge,
  Yarn/Intermediary for Fabric), scaffolding a buildable Gradle project for
  the target version, attempting a real compile.
- **Automatic when a known rule exists:** a curated, growing rule-set of
  documented breaking API changes per version bracket (see `modporter/rules/`,
  not yet started).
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

**A note on Mixin.** Mods (very common on Fabric, also used on Forge) that
use Mixin declare `@Shadow` members whose *names themselves* are the
target-resolution mechanism, backed by a separate "refmap" JSON. A correct
generic bytecode remapper leaves these names alone by design — so a Mixin
mod's remap output will have a handful of intermediary/SRG-looking names
left over on purpose, not by bug. `remap.py`'s `RemapReport` surfaces these
via `unresolved_symbols` rather than hiding them.

## Status

**Fabric pipeline (prioritized): jar → readable Java source, working and
validated end-to-end** against a real mod (AppleSkin 1.15.2 → its actual
Intermediary/Yarn names, then decompiled to real, readable `.java` — 32/33
symbols resolved automatically, the one holdout being an expected Mixin
`@Shadow` field). Forge's equivalent SRG↔official pipeline was validated
manually against the same mod but isn't formalized into code yet.

Not yet built: target-version project scaffolding, the compile-attempt/report
loop, and the breaking-change rule-set. See the task list in-session for
current detail.

## Requirements

- Python 3.11+ (for stdlib `tomllib`)
- A JDK 17+ runtime for the decompiler specifically (Vineflower needs it; the
  other tools run fine on an old JRE 8). This project doesn't require a
  system-wide JDK install — `decompile.py` looks for a portable Temurin
  extraction under `jdk/jdk-17.*/` (see `tools.find_local_jdk_java`). Grab a
  "JDK ... .zip" (not the installer) for your OS/arch from
  https://adoptium.net and extract it into `jdk/`.
- Internet access (for mapping/tool downloads and, eventually, the target
  project's Gradle wrapper)

## Usage

```bash
python -m modporter inspect path/to/mod.jar
```

The rest of the pipeline (`remap.py`, `decompile.py`) is real, tested code
but doesn't have CLI subcommands wired up yet — see their docstrings/tests
for the current Python API, e.g.:

```python
from pathlib import Path
from modporter.remap import remap_fabric_mod_to_named
from modporter.decompile import decompile_jar

report = remap_fabric_mod_to_named(Path("MyMod.jar"), "1.15.2")
print(report.summary_line())
decompile_jar(report.output_jar, Path("out/MyMod-src"))
```

## Layout

```
modporter/          the tool itself (Python package)
  cli.py             entrypoint (currently just `inspect`)
  jarinfo.py         loader/version/modid detection (no network)
  net.py             shared fetch-with-disk-cache helpers
  mappings.py        Mojang official mappings (obf<->human) + vanilla jar fetch
  fabric_mappings.py Fabric Intermediary/Yarn mappings (Tiny v2)
  classfile.py        constant-pool symbol scanner (what naming scheme is this jar?)
  tools.py           downloads/verifies/runs external Java tools (mergetool,
                       installertools, FART, tiny-remapper, Vineflower)
  remap.py           orchestrates the above into a jar with real symbol names
  decompile.py       Vineflower wrapper (needs a local JDK 17+, see above)
  scaffold.py        generates target Gradle project (not started)
  rewrite.py         applies rules/ to decompiled source (not started)
  build.py           drives gradle, parses errors (not started)
  report.py          human-readable output (not started)
  rules/             curated per-version-bracket breaking-change rules (not started)
tools/               downloaded external jars (gitignored)
cache/               downloaded mapping/vanilla-jar data (gitignored)
jdk/                 portable JDK 17+ extraction for the decompiler (gitignored)
work/                scratch space per port job (gitignored)
```
