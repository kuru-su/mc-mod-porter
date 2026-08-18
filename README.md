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
  symbols using published mapping data (Yarn/Intermediary for Fabric, Mojang
  official + SRG for Forge), scaffolding a buildable Gradle project for the
  target version, attempting a real compile.
- **Automatic when a known rule exists:** a curated, growing rule-set of
  documented breaking API changes per version bracket (`modporter/rules/`,
  not started yet).
- **Reported, not silently patched:** anything the rules don't cover shows up
  as a structured compile-error report (file, line, message), instead of
  being papered over.

For small hops within one API era you can expect a high automatic success
rate. For big hops across era boundaries (e.g. 1.15 → 1.16, which crosses
Minecraft's major rendering-pipeline rewrite) expect a partially-ported
project plus a real error report — not a finished jar — until the rule-set
grows to cover what that era changed.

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
via `unresolved_symbols` rather than hiding them. Similarly, the refmap JSON
itself isn't updated for the target version yet — a real Mixin-heavy port
still needs that step before it'll actually *run*, even once it compiles.

## Status

**Fabric pipeline: complete, validated end-to-end on a real mod.** Ran
AppleSkin (a real, MIT-licensed food/saturation mod) all the way through:
jar → remapped to Yarn names (32/33 symbols resolved automatically; the
holdout is the expected Mixin refmap case above) → decompiled to real,
readable `.java` → scaffolded into a fresh Fabric Loom 1.17.19 / Gradle 9.7.0
project targeting 1.16.5 → attempted a real compile → got back 72 genuine,
structured compile errors (`PacketByteBuf` moved packages,
`blit`/`fill` gained a `MatrixStack` parameter — the actual 1.16 rendering
overhaul, cross-checked against the mod author's real 1.16.5 source, which
made the identical changes).

That's the core, hardest-to-validate claim of this whole project — "can this
actually bridge a real mod across a real version gap without human
babysitting for the mechanical parts" — proven true for Fabric.

The whole pipeline is wired up as a single CLI command, `modporter port` —
see Usage below — and includes a small, real breaking-change rule-set
(`modporter/rules/`): one seeded rule (the `Pair` type change found above)
measurably took the AppleSkin port from 60 to 58 real compile errors. The
*other* finding (`blit`/`fill` needing a new `MatrixStack` argument)
deliberately isn't automated — fixing it means threading a new parameter
through whichever method calls it, which isn't safe for a blind regex rule
and is left as a reported error instead. That distinction — mechanical
rename vs. structural change — is the dividing line the whole rule-set
should keep respecting as it grows.

**Tested against a harder mod too** — Lithium (a real performance mod, 219
classes, heavy Mixin usage across dozens of files) — which surfaced two more
real, systemic findings, both fixed:

- **Access wideners.** Mods that reach into vanilla internals ship an
  "access widener" file. It's *intermediary*-namespaced as distributed, but
  Fabric Loom's `accessWidenerPath` needs it in *named* namespace (that's
  Loom's own build-time output direction) — pointing Loom at the raw
  distributed file fails outright with "Namespace mismatch". Fixed by
  translating it through the target version's Yarn mapping, the same way
  the mod's bytecode already gets translated (`fabric_mappings.remap_access_widener`).
- **Mixin self-casts.** Mixin's well-known `(Target)(Object)this` idiom
  (needed because a Mixin class has no real compile-time relationship to
  its target) decompiles down to a simpler `(Target)this`, which then
  correctly fails to compile. Fixed narrowly — only casts of literal `this`
  matching the file's own declared `@Mixin` target, which is provably safe
  (reproduces identical bytecode) — as `rewrite.fix_mixin_self_casts()`.

Effect on Lithium 1.16.5→1.16.4 (chosen as a near-zero real version gap, to
isolate these mechanical issues from genuine breaking changes): **~103 → 26
→ 14 errors** through the two fixes in sequence. Cross-checked for
regressions on AppleSkin too — no regression, and a small bonus improvement
(58→56) since it has Mixin self-casts as well.

**Does it work for all versions? No — and the failure mode matters more
than a yes/no.** Tested the same Lithium jar against several targets to
separate "the toolchain breaks" from "the API genuinely changed" — numbers
below are exact counts, verified after fixing a real error-counting bug
(see below the table):

| Target | Result | Why |
|---|---|---|
| 1.16.4 (trivial hop) | 14 errors | genuine remaining gaps, not toolchain issues |
| 1.18.2 (crosses the 1.18 world-gen rewrite) | 393 errors | Mojang rewrote the biome/world-layer system once at 1.18 |
| 1.20.1 (further past that rewrite) | 450 errors | same rewrite's shape, plus some additional 1.19/1.20 drift |

So: the pipeline itself (remap → decompile → scaffold → compile → report)
held up fine across every target tried, including ones that needed real
toolchain adjustments during development (see JDK 17 vs 21 above). What
*doesn't* scale automatically is coverage for large, one-time API rewrites
— exactly what the rule-set is for, and exactly why it's meant to grow from
real findings rather than be built speculatively.

**Tested against a closed-source mod too** — Xaero's Minimap ("All Rights
Reserved", no public source, 717 classes — kept strictly local for this
technical test, never redistributed). Confirms the pipeline works
identically regardless of source availability: it only ever operates on the
compiled `.jar` — `remap`/`decompile`/`scaffold`/`compile` never fetch or
need a GitHub repo. (The AppleSkin/Lithium source browsing earlier in this
project's history was purely to *validate our own output*, not something
the pipeline itself relies on.)

It surfaced a genuinely new failure category, though: this mod declares a
dependency on *another mod* (`xaerolib`, a shared library, not bundled in
the jar) — `depends: {"xaerolib": ">=1.0", ...}`. Our scaffold only adds
Minecraft/Fabric API/Loader as dependencies, so compiling without that
library cascades into thousands of "cannot find symbol" errors having
nothing to do with version porting. Left unfixed (added as a known gap,
not a rushed fix) — the correct behavior is adding a `--extra-dependency`
mechanism, not guessing.

That test also caught a real accuracy bug worth calling out here directly:
the first count reported for this mod was "200 errors", capped by javac's
default `-Xmaxerrs` and Gradle's habit of reprinting a failed task's error
list twice in its console output (once live, once in the failure summary).
The *true* count was **4,254** — 22x higher. Fixed by deduping on
(file, line, message) and raising `-Xmaxerrs` in the generated project.
Re-checked Lithium's earlier "200" too — the real count there was 393, not
200. Worth remembering: an error count from this tool is only as honest as
the reporting underneath it, and that's now been checked, not assumed.

Forge's equivalent pipeline (SRG↔official bridging) was validated manually in
an earlier session against the same mod but isn't formalized into module code
yet.

## Requirements

- Python 3.11+ (for stdlib `tomllib`)
- Two local JDKs, as portable Temurin zip extractions under `jdk/` — no
  system-wide install, no admin rights:
  - **JDK 17+** for the decompiler (Vineflower's own bytecode needs it)
  - **JDK 21+** for driving Gradle/Fabric Loom itself (found by hitting the
    real version-mismatch error during development — Loom 1.17.x needs a
    newer JVM to run than the Minecraft versions it can build *for*)

  Grab a "JDK ... .zip" (not the installer) for your OS/arch from
  https://adoptium.net and extract each into `jdk/` (e.g. `jdk/jdk-21.0.12+8/`).
- Internet access — mapping/tool downloads, and Gradle/Loom's own downloads
  on first build of a scaffolded project (~100-200MB, one-time per MC version)

## Usage

```bash
python -m modporter inspect path/to/mod.jar
python -m modporter port path/to/mod.jar --to 1.16.5
```

`port` runs the whole pipeline (remap → decompile → apply known-fix rules →
scaffold → compile attempt) and prints a structured report; on failure the
scaffolded project is left in place (`<modid>-<version>-port/` by default,
or `--output-dir`) for manual fixes. Fabric only for now — a Forge jar is
rejected with a clear message rather than silently mishandled.

For finer control, or to script something the CLI doesn't expose yet, the
same pipeline is available as a Python API:

```python
from pathlib import Path
from modporter.remap import port_fabric_mod_source
from modporter.decompile import decompile_jar
from modporter.scaffold import scaffold_fabric_project, latest_fabric_api_version_for
from modporter.build import compile_project

report = port_fabric_mod_source(Path("MyMod.jar"), "1.16.5")
print(report.summary_line())

decompile_jar(report.output_jar, Path("out/MyMod-src"))

scaffold_fabric_project(
    Path("out/MyMod-1.16.5"), mod_id="mymod", minecraft_version="1.16.5",
    fabric_api_version=latest_fabric_api_version_for("1.16.5"),
    decompiled_source_dir=Path("out/MyMod-src"),
)

build_report = compile_project(Path("out/MyMod-1.16.5"))
print(build_report.summary_line())
for e in build_report.errors:
    print(f"  {e.file}:{e.line}: {e.message}")
```

## Layout

```
modporter/          the tool itself (Python package)
  cli.py             entrypoint (`inspect`, `port` — Fabric only so far)
  jarinfo.py         loader/version/modid detection (no network)
  net.py             shared fetch-with-disk-cache helpers
  mappings.py        Mojang official mappings (obf<->human) + vanilla jar fetch
  fabric_mappings.py Fabric Intermediary/Yarn mappings (Tiny v2)
  classfile.py       constant-pool symbol scanner (what naming scheme is this jar?)
  tools.py           downloads/verifies/runs external Java tools (mergetool,
                       installertools, FART, tiny-remapper, Vineflower) +
                       finds local portable JDKs
  remap.py           orchestrates the above into a jar with real symbol names
  decompile.py       Vineflower wrapper (needs a local JDK 17+)
  scaffold.py        generates a buildable target Fabric Loom project
  build.py           drives Gradle, parses javac errors into a structured report
  rewrite.py         applies rules/ to decompiled source (conservative, file-scoped)
  report.py          human-readable output formatting (not started; CLI prints inline for now)
  rules/             curated breaking-change rules (one real seeded rule so far)
tools/               downloaded external jars (gitignored)
cache/               downloaded mapping/vanilla-jar data (gitignored)
jdk/                 portable JDK 17+/21+ extractions (gitignored)
work/                scratch space per port job (gitignored)
```
