import pytest

from modporter.fabric_mappings import (
    AccessWidenerFormatError,
    parse_tiny_v2,
    remap_access_widener,
)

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


def test_parses_header_namespaces():
    result = parse_tiny_v2(SAMPLE_TINY_V2)
    assert result.namespaces == ["intermediary", "named"]


def test_parses_classes():
    result = parse_tiny_v2(SAMPLE_TINY_V2)
    assert len(result.classes) == 3
    player = result.class_index("intermediary")["net/minecraft/class_1657"]
    assert player["named"] == "net/minecraft/entity/player/PlayerEntity"


def test_parses_inner_class():
    result = parse_tiny_v2(SAMPLE_TINY_V2)
    inner = result.class_index("intermediary")["net/minecraft/class_1657$1"]
    assert inner["named"] == "net/minecraft/entity/player/PlayerEntity$1"


def test_parses_methods_with_correct_owner():
    result = parse_tiny_v2(SAMPLE_TINY_V2)
    matches = result.find_method("intermediary", "method_7589")
    assert len(matches) == 1
    m = matches[0]
    assert m.names["named"] == "getSaturationLevel"
    assert m.descriptor == "()F"
    assert m.owner_names["intermediary"] == "net/minecraft/class_1657"


def test_methods_from_different_classes_not_confused():
    result = parse_tiny_v2(SAMPLE_TINY_V2)
    food_level = result.find_method("intermediary", "method_7586")[0]
    assert food_level.owner_names["intermediary"] == "net/minecraft/class_1702"
    assert food_level.names["named"] == "getFoodLevel"


def test_parses_fields():
    result = parse_tiny_v2(SAMPLE_TINY_V2)
    assert len(result.fields) == 1
    f = result.fields[0]
    assert f.names["intermediary"] == "field_7752"
    assert f.names["named"] == "exhaustion"
    assert f.descriptor == "F"


def test_param_lines_do_not_break_parsing():
    # The `p` line under getSaturationLevel should be skipped, not mistaken
    # for a new method/field/class.
    result = parse_tiny_v2(SAMPLE_TINY_V2)
    assert len(result.methods) == 3


def test_rejects_non_tiny_v2_input():
    with pytest.raises(ValueError):
        parse_tiny_v2("not a tiny file\njust some text\n")


def test_rejects_tiny_v1():
    # Tiny v1 has a different, incompatible header ("v1" not "tiny\t2\t...")
    with pytest.raises(ValueError):
        parse_tiny_v2("v1\tintermediary\tnamed\n")


def test_empty_input():
    with pytest.raises(ValueError):
        parse_tiny_v2("")


def test_three_namespace_file():
    # Files like Fabric's Intermediary mapping have official/intermediary
    # columns; some Yarn distributions carry a 3rd (e.g. official too).
    three_ns = (
        "tiny\t2\t0\tofficial\tintermediary\tnamed\n"
        "c\ta\tnet/minecraft/class_1657\tnet/minecraft/entity/player/PlayerEntity\n"
        "\tf\tF\ta\tfield_7752\texhaustion\n"
    )
    result = parse_tiny_v2(three_ns)
    assert result.namespaces == ["official", "intermediary", "named"]
    cls = result.classes[0]
    assert cls == {
        "official": "a",
        "intermediary": "net/minecraft/class_1657",
        "named": "net/minecraft/entity/player/PlayerEntity",
    }
    f = result.fields[0]
    assert f.names["official"] == "a"
    assert f.names["named"] == "exhaustion"


# --- remap_access_widener ---------------------------------------------------

SAMPLE_ACCESS_WIDENER = """\
accessWidener\tv1\tintermediary
accessible\tclass\tnet/minecraft/class_1657
accessible\tmethod\tnet/minecraft/class_1657\tmethod_7589\t()F
accessible\tfield\tnet/minecraft/class_1657\tfield_7752\tF
"""


def test_remap_access_widener_translates_header_namespace():
    result = remap_access_widener(SAMPLE_ACCESS_WIDENER, parse_tiny_v2(SAMPLE_TINY_V2))
    assert result.splitlines()[0] == "accessWidener\tv1\tnamed"


def test_remap_access_widener_translates_class_entry():
    result = remap_access_widener(SAMPLE_ACCESS_WIDENER, parse_tiny_v2(SAMPLE_TINY_V2))
    assert "accessible\tclass\tnet/minecraft/entity/player/PlayerEntity" in result.splitlines()


def test_remap_access_widener_translates_method_entry_and_descriptor():
    result = remap_access_widener(SAMPLE_ACCESS_WIDENER, parse_tiny_v2(SAMPLE_TINY_V2))
    lines = result.splitlines()
    method_line = next(l for l in lines if l.startswith("accessible\tmethod"))
    assert method_line == (
        "accessible\tmethod\tnet/minecraft/entity/player/PlayerEntity\tgetSaturationLevel\t()F"
    )


def test_remap_access_widener_translates_field_entry():
    result = remap_access_widener(SAMPLE_ACCESS_WIDENER, parse_tiny_v2(SAMPLE_TINY_V2))
    lines = result.splitlines()
    field_line = next(l for l in lines if l.startswith("accessible\tfield"))
    assert field_line == "accessible\tfield\tnet/minecraft/entity/player/PlayerEntity\texhaustion\tF"


def test_remap_access_widener_translates_descriptor_class_refs():
    aw = (
        "accessWidener\tv1\tintermediary\n"
        "accessible\tmethod\tnet/minecraft/class_1702\tmethod_7586\t()Lnet/minecraft/class_1657;\n"
    )
    result = remap_access_widener(aw, parse_tiny_v2(SAMPLE_TINY_V2))
    assert "()Lnet/minecraft/entity/player/PlayerEntity;" in result


def test_remap_access_widener_leaves_unresolvable_symbol_unchanged():
    # A symbol not present in the target mapping (genuinely removed/renamed,
    # not just a stable rename) should pass through as-is rather than be
    # dropped — it'll surface as a real compile error downstream instead of
    # silently vanishing.
    aw = "accessWidener\tv1\tintermediary\naccessible\tclass\tnet/minecraft/class_99999\n"
    result = remap_access_widener(aw, parse_tiny_v2(SAMPLE_TINY_V2))
    assert "net/minecraft/class_99999" in result


def test_remap_access_widener_preserves_comments_and_blank_lines():
    aw = (
        "accessWidener\tv1\tintermediary\n"
        "# a comment\n"
        "\n"
        "accessible\tclass\tnet/minecraft/class_1657\n"
    )
    result = remap_access_widener(aw, parse_tiny_v2(SAMPLE_TINY_V2))
    assert "# a comment" in result.splitlines()


def test_remap_access_widener_rejects_missing_header():
    with pytest.raises(AccessWidenerFormatError):
        remap_access_widener("not a real file\n", parse_tiny_v2(SAMPLE_TINY_V2))


def test_remap_access_widener_rejects_empty_input():
    with pytest.raises(AccessWidenerFormatError):
        remap_access_widener("", parse_tiny_v2(SAMPLE_TINY_V2))


def test_remap_access_widener_noop_when_already_target_namespace():
    aw = "accessWidener\tv1\tnamed\naccessible\tclass\tnet/minecraft/entity/player/PlayerEntity\n"
    result = remap_access_widener(aw, parse_tiny_v2(SAMPLE_TINY_V2))
    assert result == aw
