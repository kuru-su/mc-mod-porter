# mc-mod-porter

[![tests](https://github.com/kuru-su/mc-mod-porter/actions/workflows/test.yml/badge.svg)](https://github.com/kuru-su/mc-mod-porter/actions/workflows/test.yml)

Takes a compiled **Fabric** mod `.jar` and moves it to another Minecraft
version. It does the mechanical work, tries a real build, and either gives you
a new jar or a list of exactly what is left to fix by hand.

```
modporter port SomeMod-1.20.1.jar --to 1.21.1
```

It needs only the jar, not the mod's source code.

## What to expect

Porting a mod can't be fully automatic. Minecraft doesn't only rename things
between versions, it removes and redesigns them, and then somebody has to
decide what the mod should do instead. So:

- **Small mod, or a small version jump:** good chance of a working jar.
- **Mod that touches a lot of Minecraft's code, or a big jump:** you get a
  Gradle project with most of the work done, plus the list of remaining errors.

Measured with version 0.2.0:

| Mod | From → to | Result |
|---|---|---|
| [Sample mod](tests/sample-mod) (Mixin, `@Shadow`, `@Accessor`, access widener) | 1.20.1 → 1.21.1 | builds, **runs in the game** |
| Sample mod | 1.20.1 → 26.4.1 | builds, **runs in the game** |
| A small client mod (19 source files) | 26.2 → 26.4.1 | 2 errors left |
| Lithium 0.6.6 (219 classes, almost all Mixins) | 1.16.5 → 1.16.4 | 4 errors left |
| AppleSkin 1.0.11 | 1.15 → 1.16.5 | 28 errors left (1.16 redesigned rendering) |
| Lithium 0.6.6 | 1.16.5 → 1.18.2 | 226 errors left (1.18 redesigned world generation) |
| Lithium 0.6.6 | 1.16.5 → 1.20.1 | 241 errors left |

No third-party mod in this table came out finished. Only the sample mod did.

## Supported

| | |
|---|---|
| Fabric mods, to any release from 1.14 to 1.21.11 | yes |
| Fabric mods, to 26.1 and newer | yes, from older versions too |
| Mods made for 26.1+, back to 1.21.11 or older | no |
| Forge, NeoForge, Quilt mods | no (`inspect` can read them, `port` can't) |
| Changing loader (Forge → Fabric) | no |
| Snapshots and pre-releases | no |
| Mods written in Kotlin or Scala | no, they don't decompile to usable Java |

Targets I have actually built: 1.16.4, 1.16.5, 1.18.2, 1.20.1, 1.21.1 and
26.4.1. The others should work the same way but are untested.

## Install

You need:

- **Python 3.11+**
- **Java 25 (a JDK)**, for every target version: the current Fabric build tool
  requires it. Get it from [Adoptium](https://adoptium.net). It is found
  through `JAVA_HOME`, `PATH`, or a zip extracted into a `jdk/` folder (see
  [Where files go](#where-files-go)).
- An internet connection, and a few GB of disk space for Minecraft, its
  mappings and Gradle.

```
pip install git+https://github.com/kuru-su/mc-mod-porter
```

Or clone the repository and run `python -m modporter` inside it. There are no
Python dependencies.

## Use

See what a jar is:

```
modporter inspect SomeMod.jar
```

Port it:

```
modporter port SomeMod.jar --to 1.21.1
```

| Option | |
|---|---|
| `--to VERSION` | Target Minecraft version (required) |
| `--output-dir DIR` | Where the project goes. Default: `<modid>-<version>-port` |
| `--lib JAR` | Another mod this one needs, **in its version for the target**. Repeatable |
| `--force` | Redo a port. Discards your changes in that output folder |
| `--maven-group GROUP` | Gradle group of the new project |

The first port to a version takes a few minutes, because it downloads and
prepares that Minecraft version. Later ones take about one minute.

The output folder contains:

- `build/libs/<modid>-<version>+mc<target>.jar`: the ported mod, if the build
  succeeded
- `PORT_REPORT.md`: every remaining error, and every Mixin reference that no
  longer exists in the target
- `src/`, `build.gradle`, ...: a normal Fabric project you can open in an IDE
- `_work/`: intermediate files and the full build log

The exit code is 0 only if a jar was built.

### Finishing a port by hand

1. Open `PORT_REPORT.md` and start with the Mixin references: those crash the
   game even when the code compiles.
2. Fix the errors in `src/main/java`. The
   [Fabric blog](https://fabricmc.net/blog/) describes the changes in each
   version.
3. Run `gradlew build` in the folder, with `JAVA_HOME` set to Java 25.
4. **Test in the game, on a copy of your world.** Code that compiles can still
   behave wrongly.

"Cannot find symbol" for classes that aren't Minecraft's usually means the mod
needs another mod. Pass that one with `--lib`.

## How it works

1. **Rename.** Fabric mods are published with "Intermediary" names
   (`method_1574`), which stay the same across versions as long as the thing
   itself does. Translating them with the *target* version's
   [Yarn](https://github.com/FabricMC/yarn) names fixes every plain rename at
   once. Minecraft 26.1+ has no Yarn, so there it uses Mojang's own names.
2. **Decompile** to Java with [Vineflower](https://vineflower.org), giving it
   the target's Minecraft jar so that types come out right.
3. **Fix Mixins.** Mixins refer to Minecraft by text, which step 1 can't see.
   Each text is looked up in the jar's refmap and rewritten for the target.
   Without this the port compiles and then crashes on start. Known API changes
   with one safe fix are applied too (`modporter/rules/`).
4. **Create a Gradle project** with the right Java version, the translated
   access widener, and updated `fabric.mod.json`.
5. **Build**, and turn the compiler output into a report.

Anything it isn't sure about, it reports. It never guesses a fix to make an
error disappear, because that turns a visible error into a hidden bug.

### Known gaps

- Libraries bundled inside the jar are kept as they are, not ported.
- Mixin checks cover names only. If a method still exists but its code changed,
  an injection into the middle of it can fail when the game starts.
- Asset, recipe and data pack format changes are not handled.
- Decompiled code has no comments, and some of its errors come from
  decompiling, not from the version change.
- There is only one API-change rule so far.

## Where files go

Downloads are kept in `cache/`, `tools/` and `jdk/` inside the clone, or in
`~/.cache/mc-mod-porter/` for a pip install. Set `MODPORTER_HOME` to use
another folder. Deleting `cache/` and `tools/` is always safe.

## Safety

- Everything is downloaded from the official servers of Mojang, FabricMC,
  MinecraftForge, Maven Central, Gradle and Modrinth. The Java tools and Gradle
  are pinned to exact versions and checked by SHA-256.
- Porting never runs the mod's own code, and text from the jar is checked
  before it reaches the build. Running the ported mod does run its code, so
  only port mods you trust.

## Licenses and permission

This tool is [MIT licensed](LICENSE). The mods you port are not yours because
you ported them. Porting one for yourself is usually fine, but **publishing the
result needs a license that allows it, or the author's permission**. Check
first, and ask whether the author already has a version for your target.

Minecraft's code and mappings are under Mojang's terms. Don't publish the
`cache/` folder or decompiled Minecraft code.

Not an official Minecraft product. Not approved by or associated with Mojang
or Microsoft.

## Development

```
pip install -e .[dev]
pytest
```

The tests need no network and no Java. After changing the pipeline, also do a
real port: build `tests/sample-mod` with Gradle 9.9+ and Java 25, port the jar,
and start the game with it. It prints `[porttest] tick ok` and quits.

Adding a rule to `modporter/rules/` has one requirement: you hit the error in a
real port and checked that the fix is right.

| Module | |
|---|---|
| `cli.py` | Commands, and the report |
| `jarinfo.py` | Which loader, mod and version is this jar? |
| `classfile.py` | Which naming scheme does its bytecode use? |
| `mappings.py`, `fabric_mappings.py` | Mojang, Intermediary and Yarn names |
| `remap.py`, `decompile.py` | Steps 1 and 2 |
| `mixins.py`, `rewrite.py`, `rules/` | Step 3 |
| `scaffold.py`, `build.py` | Steps 4 and 5 |
| `tools.py`, `net.py` | Finding Java, running tools, downloads |
