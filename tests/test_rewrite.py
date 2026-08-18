from modporter.rewrite import apply_rules
from modporter.rules import RULES

SAMPLE_SOURCE_WITH_OLD_PAIR = """\
package squeek.appleskin.helpers;

import org.apache.commons.lang3.tuple.Pair;

public class FoodHelper {
    public static boolean isRotten() {
        for (Pair<Object, Float> effect : getEffects()) {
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

    report = apply_rules(tmp_path)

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

    report = apply_rules(tmp_path)

    assert len(report.applied) == 1
    assert report.applied[0].rule_id == "fabric-1.16-fooddata-pair-type"
    assert report.applied[0].file == f
    assert "fabric-1.16-fooddata-pair-type x1" in report.summary_line()


def test_apply_rules_does_not_touch_unrelated_files(tmp_path):
    f = tmp_path / "Unrelated.java"
    f.write_text(SAMPLE_SOURCE_UNRELATED, encoding="utf-8")

    report = apply_rules(tmp_path)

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

    report = apply_rules(tmp_path)

    assert len(report.applied) == 1
    assert report.applied[0].file == matching
    assert unrelated.read_text(encoding="utf-8") == SAMPLE_SOURCE_UNRELATED


def test_apply_rules_is_idempotent(tmp_path):
    f = tmp_path / "FoodHelper.java"
    f.write_text(SAMPLE_SOURCE_WITH_OLD_PAIR, encoding="utf-8")

    apply_rules(tmp_path)
    once = f.read_text(encoding="utf-8")
    report2 = apply_rules(tmp_path)
    twice = f.read_text(encoding="utf-8")

    assert once == twice
    # second pass shouldn't re-match (old import is already gone)
    assert report2.applied == []


def test_all_registered_rules_have_nonempty_rationale():
    for rule in RULES:
        assert rule.rationale.strip()
        assert rule.description.strip()
        assert rule.substitutions
