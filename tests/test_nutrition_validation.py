import pytest

from nutrition_validation import (
    calculate_macro_energy,
    assess_nutrition,
    validate_nutrition_estimate,
)


def test_macro_energy():

    assert calculate_macro_energy(
        66, 70, 5
    ) == 589


def test_real_inconsistent_estimate():

    result = assess_nutrition({
        "calories": 505,
        "protein": 66,
        "carbs": 70,
        "fat": 5,
    })

    assert result["status"] == "inconsistent"

    assert result["difference_kcal"] == 84

    assert result["macro_energy_kcal"] == 589


def test_strict_estimate_validation():

    with pytest.raises(
        ValueError,
        match="589",
    ):

        validate_nutrition_estimate({
            "calories": 505,
            "protein": 66,
            "carbs": 70,
            "fat": 5,
        })


def test_consistent_estimate():

    result = assess_nutrition({
        "calories": 589,
        "protein": 66,
        "carbs": 70,
        "fat": 5,
    })

    assert result["status"] == "consistent"


def test_reasonable_rounding():

    result = assess_nutrition({
        "calories": 580,
        "protein": 66,
        "carbs": 70,
        "fat": 5,
    })

    assert result["status"] == "consistent"


@pytest.mark.parametrize(
    "field",
    ["calories", "protein", "carbs", "fat"],
)
def test_unknown_values(field):

    data = {
        "calories": 589,
        "protein": 66,
        "carbs": 70,
        "fat": 5,
    }

    data[field] = None

    result = assess_nutrition(data)

    assert result["status"] == "incomplete"

    assert data[field] is None


@pytest.mark.parametrize(
    "value",
    [-1, True, float("nan"), float("inf"), "66"],
)
def test_invalid_values(value):

    with pytest.raises(ValueError):

        assess_nutrition({
            "protein": value,
        })


def test_zero_values():

    result = assess_nutrition({
        "calories": 0,
        "protein": 0,
        "carbs": 0,
        "fat": 0,
    })

    assert result["status"] == "consistent"


def test_reported_values_not_modified():

    data = {
        "calories": 505,
        "protein": 66,
        "carbs": 70,
        "fat": 5,
    }

    original = dict(data)

    assess_nutrition(data)

    assert data == original


def test_correction_uses_complete_record():

    existing = {
        "calories": 589,
        "protein": 66,
        "carbs": 70,
        "fat": 5,
    }

    changes = {
        "calories": 505,
    }

    result = assess_nutrition({
        **existing,
        **changes,
    })

    assert result["status"] == "inconsistent"


def test_empty_nutrition():

    assert assess_nutrition({})[
        "status"
    ] == "incomplete"
