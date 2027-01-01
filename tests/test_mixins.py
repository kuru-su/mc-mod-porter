import json

import pytest

from modporter.fabric_mappings import NameTranslator, parse_tiny_v2
from modporter.mixins import finish_names

MAPPING = """tiny\t2\t0\tintermediary\tnamed
c\tnet/minecraft/class_310\tnet/minecraft/client/Minecraft
\tm\t()V\tmethod_1574\ttick
\tf\tI\tfield_1752\trightClickDelay
"""

MIXIN = """\
package a;

@Mixin(Minecraft.class)
class GameMixin {
   @Shadow int field_1752;
   @Inject(method = "oldTick", at = @At(value = "INVOKE", target = "Lnet/minecraft/class_310;method_1574()V"))
   void a() {}
   @Accessor("itemUseCooldown")
   int b();
   @Inject(method = "removed", at = @At("HEAD"))
   void c() {}
}
"""


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "GameMixin.java").write_text(MIXIN, encoding="utf-8")
    (tmp_path / "a" / "Plain.java").write_text(
        'class Plain { int x = field_1752; String s = "method_1574"; }\n', encoding="utf-8"
    )
    (tmp_path / "fabric.mod.json").write_text(
        json.dumps({"mixins": [{"config": "m.json", "environment": "client"}]}), encoding="utf-8"
    )
    (tmp_path / "m.json").write_text('{"package": "a", "refmap": "r.json"}', encoding="utf-8")
    (tmp_path / "r.json").write_text(
        json.dumps(
            {
                "mappings": {
                    "a/GameMixin": {
                        "oldTick": "Lnet/minecraft/class_310;method_1574()V",
                        "itemUseCooldown": "field_1752:I",
                        "removed": "Lnet/minecraft/class_310;method_9999()V",
                    },
                    "a/NotInJar": {"x": "field_1752:I"},
                }
            }
        ),
        encoding="utf-8",
    )
    return tmp_path


def test_finish_names(tree):
    report = finish_names(tree, NameTranslator(parse_tiny_v2(MAPPING)))
    text = (tree / "a" / "GameMixin.java").read_text(encoding="utf-8")

    assert "@Shadow int rightClickDelay;" in text
    assert 'method = "Lnet/minecraft/client/Minecraft;tick()V"' in text
    assert 'target = "Lnet/minecraft/client/Minecraft;tick()V"' in text
    assert '@Accessor("rightClickDelay")' in text
    # Unresolvable: keeps the developer's name, and is reported.
    assert 'method = "removed"' in text
    assert report.unresolved == [("a/GameMixin.java", "removed")]
    assert report.resolved == 2

    assert not (tree / "r.json").exists()
    assert "refmap" not in json.loads((tree / "m.json").read_text(encoding="utf-8"))


def test_reflection_strings_outside_mixins_stay(tree):
    finish_names(tree, NameTranslator(parse_tiny_v2(MAPPING)))
    text = (tree / "a" / "Plain.java").read_text(encoding="utf-8")
    assert 'int x = rightClickDelay; String s = "method_1574";' in text


def test_refmap_outside_the_jar_is_not_touched(tree):
    outside = tree.parent / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    (tree / "m.json").write_text('{"refmap": "../outside.json"}', encoding="utf-8")
    finish_names(tree, NameTranslator(parse_tiny_v2(MAPPING)))
    assert outside.exists()
