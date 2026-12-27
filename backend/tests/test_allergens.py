"""Eligibility rules, unit level (no database) plus the exact regression case from the audit."""
import pytest

from app.core.config import Settings
from app.models import Dish, UserProfile
from app.services.commerce import block_reason

STRICT = Settings(_env_file=None)
LENIENT = Settings(_env_file=None, allergen_strict_mode=False)

def verdict(allergens, user=("veg", ["peanuts"]), settings=STRICT, diet="veg", jain=False):
    dish = Dish(diet=diet, jain_friendly=jain, allergens=allergens)
    return block_reason(dish, UserProfile(diet=user[0], allergens=user[1]), settings)

@pytest.mark.parametrize("labels,expected", [
    (["unmapped_label"], "ALLERGEN_LABEL_UNRECOGNIZED"),          # the audit's regression case
    (None, "ALLERGEN_INFORMATION_INCOMPLETE"),
    ([], None),
    (["soy"], None), (["Soy", " DAIRY "], None),                  # recognised, not conflicting
    (["peanuts"], "ALLERGEN_CONFLICT"), ([" Groundnut "], "ALLERGEN_CONFLICT"),
    (["PEANUT"], "ALLERGEN_CONFLICT"), (["peanut   butter", "soy"], "ALLERGEN_LABEL_UNRECOGNIZED"),
    (["soy", "mystery"], "ALLERGEN_LABEL_UNRECOGNIZED"),          # one known, one unknown
    (["peanuts", "mystery"], "ALLERGEN_CONFLICT"),                # a real conflict is reported first
])
def test_strict_mode_with_declared_allergen(labels, expected):
    assert verdict(labels, user=("veg", ["peanut"])) == expected  # unnormalised profile value still works

def test_user_without_allergens_is_not_blocked_by_metadata():
    for labels in (None, [], ["unmapped_label"], ["peanuts"]):
        assert verdict(labels, user=("veg", [])) is None

def test_unrecognised_user_allergen_blocks_everything():
    assert verdict([], user=("veg", ["kiwi"])) == "ALLERGEN_UNVERIFIABLE"
    assert verdict(["kiwi"], user=("veg", ["Kiwi "])) == "ALLERGEN_CONFLICT"

def test_non_strict_mode_only_checks_conflicts():
    assert verdict(None, settings=LENIENT) is None and verdict(["unmapped_label"], settings=LENIENT) is None
    assert verdict(["peanuts"], settings=LENIENT) == "ALLERGEN_CONFLICT"

@pytest.mark.parametrize("diet,dish_diet,jain,expected", [
    ("veg", "egg", False, "DIET_CONFLICT"), ("veg", "nonveg", False, "DIET_CONFLICT"),
    ("veg", None, False, "DIET_CONFLICT"), ("jain", "veg", False, "DIET_CONFLICT"),
    ("jain", "veg", True, None), ("eggetarian", "egg", False, None), ("eggetarian", "nonveg", False, "DIET_CONFLICT"),
    ("nonveg", "nonveg", False, None), ("nonveg", None, False, "DIET_CONFLICT")])
def test_diet_rules_and_allergens_still_apply(diet, dish_diet, jain, expected):
    assert verdict([], user=(diet, []), diet=dish_diet, jain=jain) == expected
    if expected is None:
        assert verdict(["peanuts"], user=(diet, ["peanuts"]), diet=dish_diet, jain=jain) == "ALLERGEN_CONFLICT"
