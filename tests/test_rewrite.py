from modporter.rewrite import apply_rules, fix_mixin_self_casts
from modporter.rules import RULES

MIXIN_WITH_SELF_CAST = """\
package me.jellysquid.mods.lithium.mixin.entity.fast_suffocation_check;

import net.minecraft.entity.Entity;
import org.spongepowered.asm.mixin.Mixin;

@Mixin(Entity.class)
public class EntityMixin {
    public Object isInsideWall() {
        ChunkAwareBlockCollisionSweeper sweeper = new ChunkAwareBlockCollisionSweeper((Entity)this, box);
        return sweeper;
    }
}
"""

MIXIN_INNER_CLASS_TARGET = """\
package a;

import org.spongepowered.asm.mixin.Mixin;

@Mixin(ChunkTicketManager.TicketDistanceLevelPropagator.class)
public class TicketDistanceLevelPropagatorMixin {
    void x() {
        Object y = (TicketDistanceLevelPropagator)this;
    }
}
"""

MIXIN_ALREADY_FIXED = """\
package a;

import org.spongepowered.asm.mixin.Mixin;

@Mixin(Entity.class)
public class EntityMixin {
    Object x() {
        return (Entity)(Object)this;
    }
}
"""

NON_MIXIN_CAST = """\
package a;

public class Plain {
    Object x() {
        return (Entity)this;
    }
}
"""

SAMPLE_SOURCE_WITH_OLD_PAIR = """\
package squeek.appleskin.helpers;

import org.apache.commons.lang3.tuple.Pair;

public class FoodHelper {
    public static boolean isRotten() {
        for (Pair<Object, Float> effect : food.getStatusEffects()) {
            if (effect.getLeft() != null && effect.getRight() > 0) {
                return true;
            }
        }
        return false;
    }
}
"""

SAMPLE_SOURCE_UNRELATED = """\
package squeek.appleskin.helpers;

import net.minecraft.entity.player.PlayerEntity;

public class Unrelated {
    public void doThing(PlayerEntity player) {
        player.getLeft(); // not actually a Pair, should not be touched
    }
}
"""


def test_apply_rules_rewrites_matching_file(tmp_path):
    f = tmp_path / "FoodHelper.java"
    f.write_text(SAMPLE_SOURCE_WITH_OLD_PAIR, encoding="utf-8")

    report = apply_rules(tmp_path, "1.16.5")

    new_text = f.read_text(encoding="utf-8")
    assert "import com.mojang.datafixers.util.Pair;" in new_text
    assert "import org.apache.commons.lang3.tuple.Pair;" not in new_text
    assert "effect.getFirst()" in new_text
    assert "effect.getSecond()" in new_text
    assert "getLeft" not in new_text
    assert "getRight" not in new_text


def test_apply_rules_records_applied_change(tmp_path):
    f = tmp_path / "FoodHelper.java"
    f.write_text(SAMPLE_SOURCE_WITH_OLD_PAIR, encoding="utf-8")

    report = apply_rules(tmp_path, "1.16.5")

    assert len(report.applied) == 1
    assert report.applied[0].rule_id == "fabric-1.16-fooddata-pair-type"
    assert report.applied[0].file == f
    assert "fabric-1.16-fooddata-pair-type x1" in report.summary_line()


def test_apply_rules_does_not_touch_unrelated_files(tmp_path):
    f = tmp_path / "Unrelated.java"
    f.write_text(SAMPLE_SOURCE_UNRELATED, encoding="utf-8")

    report = apply_rules(tmp_path, "1.16.5")

    assert f.read_text(encoding="utf-8") == SAMPLE_SOURCE_UNRELATED
    assert report.applied == []
    assert report.summary_line() == "0 rules applied"


def test_apply_rules_only_touches_matching_files_in_a_mixed_tree(tmp_path):
    matching = tmp_path / "a" / "FoodHelper.java"
    matching.parent.mkdir(parents=True)
    matching.write_text(SAMPLE_SOURCE_WITH_OLD_PAIR, encoding="utf-8")

    unrelated = tmp_path / "b" / "Unrelated.java"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text(SAMPLE_SOURCE_UNRELATED, encoding="utf-8")

    report = apply_rules(tmp_path, "1.16.5")

    assert len(report.applied) == 1
    assert report.applied[0].file == matching
    assert unrelated.read_text(encoding="utf-8") == SAMPLE_SOURCE_UNRELATED


def test_apply_rules_is_idempotent(tmp_path):
    f = tmp_path / "FoodHelper.java"
    f.write_text(SAMPLE_SOURCE_WITH_OLD_PAIR, encoding="utf-8")

    apply_rules(tmp_path, "1.16.5")
    once = f.read_text(encoding="utf-8")
    report2 = apply_rules(tmp_path, "1.16.5")
    twice = f.read_text(encoding="utf-8")

    assert once == twice
    # second pass shouldn't re-match (old import is already gone)
    assert report2.applied == []


def test_all_registered_rules_have_nonempty_rationale():
    for rule in RULES:
        assert rule.rationale.strip()
        assert rule.description.strip()
        assert rule.substitutions


def test_rule_is_skipped_for_targets_before_the_change(tmp_path):
    f = tmp_path / "FoodHelper.java"
    f.write_text(SAMPLE_SOURCE_WITH_OLD_PAIR, encoding="utf-8")
    assert apply_rules(tmp_path, "1.15.2").applied == []
    assert f.read_text(encoding="utf-8") == SAMPLE_SOURCE_WITH_OLD_PAIR


def test_a_mods_own_commons_pair_is_left_alone(tmp_path):
    f = tmp_path / "Own.java"
    source = "import org.apache.commons.lang3.tuple.Pair;\nclass Own { Object x(Pair p) { return p.getLeft(); } }\n"
    f.write_text(source, encoding="utf-8")
    assert apply_rules(tmp_path, "1.16.5").applied == []
    assert f.read_text(encoding="utf-8") == source


# --- fix_mixin_self_casts ---------------------------------------------------


def test_fix_mixin_self_casts_restores_object_intermediate(tmp_path):
    f = tmp_path / "EntityMixin.java"
    f.write_text(MIXIN_WITH_SELF_CAST, encoding="utf-8")

    report = fix_mixin_self_casts(tmp_path)

    new_text = f.read_text(encoding="utf-8")
    assert "(Entity)(Object)this" in new_text
    assert "(Entity)this" not in new_text
    assert len(report.applied) == 1
    assert report.applied[0].rule_id == "mixin-self-cast-decompiler-artifact"


def test_fix_mixin_self_casts_matches_inner_class_simple_name(tmp_path):
    f = tmp_path / "TicketDistanceLevelPropagatorMixin.java"
    f.write_text(MIXIN_INNER_CLASS_TARGET, encoding="utf-8")

    fix_mixin_self_casts(tmp_path)

    new_text = f.read_text(encoding="utf-8")
    assert "(TicketDistanceLevelPropagator)(Object)this" in new_text


def test_fix_mixin_self_casts_is_idempotent(tmp_path):
    f = tmp_path / "EntityMixin.java"
    f.write_text(MIXIN_ALREADY_FIXED, encoding="utf-8")

    report = fix_mixin_self_casts(tmp_path)

    assert f.read_text(encoding="utf-8") == MIXIN_ALREADY_FIXED
    assert report.applied == []


def test_fix_mixin_self_casts_ignores_non_mixin_files(tmp_path):
    f = tmp_path / "Plain.java"
    f.write_text(NON_MIXIN_CAST, encoding="utf-8")

    report = fix_mixin_self_casts(tmp_path)

    assert f.read_text(encoding="utf-8") == NON_MIXIN_CAST
    assert report.applied == []


def test_fix_mixin_self_casts_summary_line(tmp_path):
    f = tmp_path / "EntityMixin.java"
    f.write_text(MIXIN_WITH_SELF_CAST, encoding="utf-8")

    report = fix_mixin_self_casts(tmp_path)

    assert "mixin-self-cast-decompiler-artifact x1" in report.summary_line()


def test_fix_mixin_self_casts_generics_lists_and_own_type(tmp_path):
    f = tmp_path / "ThingMixin.java"
    f.write_text(
        "@Mixin(value = {Thing.class, Other.class}, priority = 5)\n"
        "class ThingMixin { Object a = (Thing<?>)this; Object b = (Other)this;"
        " Object c = (ThingMixin)thing; Object d = (Foreign)this; }\n",
        encoding="utf-8",
    )
    fix_mixin_self_casts(tmp_path)
    text = f.read_text(encoding="utf-8")
    assert "(Thing<?>)(Object)this" in text
    assert "(Other)(Object)this" in text
    assert "(ThingMixin)(Object)thing" in text
    assert "(Foreign)this" in text
