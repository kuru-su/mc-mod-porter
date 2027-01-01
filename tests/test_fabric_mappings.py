import pytest

from modporter.fabric_mappings import (
    AccessWidenerFormatError,
    NameTranslator,
    join_mojang_names,
    parse_tiny_v2,
    remap_access_widener,
)
from modporter.mappings import parse_official_mappings

# A trimmed-down but structurally faithful sample of real Tiny v2 output
# (modeled directly on Yarn's actual mappings/mappings.tiny for 1.15.2),
# covering: multiple classes, methods with and without params, fields, and
# an inner class.
SAMPLE_TINY_V2 = """tiny\t2\t0\tintermediary\tnamed
c\tnet/minecraft/class_1657\tnet/minecraft/entity/player/PlayerEntity
\tm\t()Lnet/minecraft/class_1702;\tmethod_7344\tgetFoodStats
\tm\t()F\tmethod_7589\tgetSaturationLevel
\t\tp\t0\t\tunused
\tf\tF\tfield_7752\texhaustion
c\tnet/minecraft/class_1702\tnet/minecraft/util/FoodStats
\tm\t()I\tmethod_7586\tgetFoodLevel
c\tnet/minecraft/class_1657$1\tnet/minecraft/entity/player/PlayerEntity$1
"""


def test_parses_classes_methods_and_fields():
    result = parse_tiny_v2(SAMPLE_TINY_V2)
    assert result.namespaces == ["intermediary", "named"]
    assert [c["named"].split("/")[-1] for c in result.classes] == [
        "PlayerEntity",
        "FoodStats",
        "PlayerEntity$1",
    ]
    method = result.methods[1]
    assert method.names["named"] == "getSaturationLevel"
    assert method.descriptor == "()F"
    assert method.owner_names["intermediary"] == "net/minecraft/class_1657"
    assert [f.names["named"] for f in result.fields] == ["exhaustion"]


def test_rejects_non_tiny_text():
    with pytest.raises(ValueError):
        parse_tiny_v2("not a mapping")


@pytest.fixture
def translator():
    return NameTranslator(parse_tiny_v2(SAMPLE_TINY_V2))


def test_translates_classes_and_members_in_both_separators(translator):
    text = "Lnet/minecraft/class_1657;method_7589()F net.minecraft.class_1702 field_7752"
    assert translator.translate(text) == (
        "Lnet/minecraft/entity/player/PlayerEntity;getSaturationLevel()F "
        "net.minecraft.util.FoodStats exhaustion"
    )


def test_unknown_nested_class_keeps_its_suffix(translator):
    assert translator.translate("net/minecraft/class_1702$Inner") == (
        "net/minecraft/util/FoodStats$Inner"
    )


def test_does_not_translate_part_of_a_longer_name(translator):
    assert translator.translate("my_method_7589 method_75891") == "my_method_7589 method_75891"


def test_missing_skips_members_that_exist_but_have_no_readable_name():
    existing = parse_tiny_v2(
        "tiny\t2\t0\tofficial\tintermediary\nc\ta\tnet/minecraft/class_1\n\tm\t()V\tb\tmethod_5\n"
    )
    translator = NameTranslator(parse_tiny_v2(SAMPLE_TINY_V2), existing)
    assert translator.missing("method_5 method_6 method_6") == ["method_6"]


# --- Mojang names for 26.1+ -------------------------------------------------

INTERMEDIARY = """tiny\t2\t0\tofficial\tintermediary
c\ta\tnet/minecraft/class_1
\tm\t(La;I[J)Lb;\tc\tmethod_1
\tm\t(I)V\tc\tmethod_2
\tf\tLb;\td\tfield_1
\tm\t()V\tlost\tmethod_3
c\tb\tnet/minecraft/class_2
"""
PROGUARD = """# comment
net.minecraft.Foo -> a:
    net.minecraft.Bar value -> d
    1:2:net.minecraft.Bar make(net.minecraft.Foo,int,long[]) -> c
    3:4:void set(int) -> c
net.minecraft.Bar -> b:
"""


def test_join_mojang_names_tells_overloads_apart():
    text = join_mojang_names(
        parse_tiny_v2(INTERMEDIARY), [parse_official_mappings(PROGUARD, "x", "client")]
    )
    joined = parse_tiny_v2(text)
    assert [c["named"] for c in joined.classes] == ["net/minecraft/Foo", "net/minecraft/Bar"]
    assert {m.names["intermediary"]: m.names["named"] for m in joined.methods} == {
        "method_1": "make",
        "method_2": "set",
        "method_3": "method_3",  # no Mojang name: stays recognisable
    }
    assert joined.methods[0].descriptor == (
        "(Lnet/minecraft/class_1;I[J)Lnet/minecraft/class_2;"
    )
    assert joined.fields[0].names["named"] == "value"


# --- access wideners --------------------------------------------------------


def test_access_widener_is_translated(translator):
    text = (
        "accessWidener v2 intermediary\n"
        "# comment\n"
        "accessible\tmethod\tnet/minecraft/class_1657\tmethod_7344\t()Lnet/minecraft/class_1702;\n"
    )
    assert remap_access_widener(text, translator, "named") == (
        "accessWidener\tv2\tnamed\n"
        "# comment\n"
        "accessible\tmethod\tnet/minecraft/entity/player/PlayerEntity\tgetFoodStats"
        "\t()Lnet/minecraft/util/FoodStats;\n"
    )
    assert remap_access_widener(text, translator, "official").startswith(
        "accessWidener\tv2\tofficial\n"
    )


def test_access_widener_without_header_is_rejected(translator):
    with pytest.raises(AccessWidenerFormatError):
        remap_access_widener("accessible class net/minecraft/class_1", translator, "named")
