import pytest

from meal_operations import (
    normalize_meal_data,
    timestamp_to_local_date,
)


NOW = "2026-12-16T20:00:00Z"

TZ = "Europe/London"


def create_meal(data, timezone=TZ):

    return normalize_meal_data(
        data,
        timezone,
        reference_time=NOW,
    )


def correct_meal(data, existing, timezone=TZ):

    return normalize_meal_data(
        data,
        timezone,
        existing=existing,
        reference_time=NOW,
    )


def test_historical_meal_without_exact_time():

    result = create_meal({
        "description": "Chicken breast",
        "consumed_date": "2026-12-15",
        "protein": 62,
    })

    assert result["consumed_date"] == "2026-12-15"
    assert result["consumed_at"] is None
    assert result["logged_at"] == NOW
    assert result["date_basis"] == "user_reported"


def test_current_day_meal():

    result = create_meal({
        "consumed_date": "2026-12-16",
        "description": "Rice",
        "date_basis": "context_resolved",
    })

    assert result["consumed_date"] == "2026-12-16"
    assert result["date_basis"] == "context_resolved"


def test_exact_consumption_time():

    result = create_meal({
        "consumed_at": "2026-12-16T08:00:00Z",
    })

    assert result["consumed_date"] == "2026-12-16"
    assert result["consumed_at"] == "2026-12-16T08:00:00Z"
    assert result["logged_at"] == NOW


def test_future_date_rejected():

    with pytest.raises(ValueError):

        create_meal({
            "consumed_date": "2026-12-17",
        })


def test_future_time_rejected():

    with pytest.raises(ValueError):

        create_meal({
            "consumed_at": "2026-12-16T21:00:00Z",
        })


def test_inconsistent_date_and_time_rejected():

    with pytest.raises(ValueError):

        create_meal({
            "consumed_date": "2026-12-15",
            "consumed_at": "2026-12-16T08:00:00Z",
        })


def test_legacy_client_compatibility():

    result = create_meal({
        "logged_at": "2026-12-15T12:00:00Z",
    })

    assert result["consumed_date"] == "2026-12-15"
    assert result["consumed_at"] is None
    assert result["date_basis"] == "legacy_inferred"


@pytest.mark.parametrize(
    "basis",
    [
        "legacy_unknown",
        "legacy_inferred",
    ],
)
def test_invalid_new_date_basis(basis):

    with pytest.raises(ValueError):

        create_meal({
            "consumed_date": "2026-12-16",
            "date_basis": basis,
        })


def test_missing_date_rejected():

    with pytest.raises(ValueError):

        create_meal({
            "description": "Chicken",
        })


def test_cross_timezone_consumption_date():

    result = create_meal(
        {
            "consumed_at": "2026-12-15T23:30:00Z",
        },
        timezone="Asia/Shanghai",
    )

    assert result["consumed_date"] == "2026-12-16"


def test_local_tomorrow_is_not_always_future():

    result = create_meal(
        {
            "consumed_date": "2026-12-17",
        },
        timezone="Asia/Shanghai",
    )

    assert result["consumed_date"] == "2026-12-17"


def test_daylight_saving_conversion():

    assert timestamp_to_local_date(
        "2026-07-15T23:30:00Z",
        "Europe/London",
    ) == "2026-07-16"


def test_correct_nutrition_preserves_dates():

    original = create_meal({
        "consumed_date": "2026-12-15",
        "calories": 600,
    })

    result = correct_meal(
        {"calories": 800},
        original,
    )

    assert result == {"calories": 800}


def test_correct_date_without_inventing_time():

    original = create_meal({
        "consumed_at": "2026-12-16T08:00:00Z",
    })

    result = correct_meal(
        {"consumed_date": "2026-12-15"},
        original,
    )

    assert result["consumed_date"] == "2026-12-15"
    assert result["consumed_at"] is None


def test_correct_exact_time():

    original = create_meal({
        "consumed_date": "2026-12-15",
    })

    result = correct_meal(
        {"consumed_at": "2026-12-16T08:00:00Z"},
        original,
    )

    assert result["consumed_date"] == "2026-12-16"
    assert result["consumed_at"] == "2026-12-16T08:00:00Z"


def test_clear_incorrect_consumption_time():

    original = create_meal({
        "consumed_at": "2026-12-16T08:00:00Z",
    })

    result = correct_meal(
        {"consumed_at": None},
        original,
    )

    assert result["consumed_date"] == "2026-12-16"
    assert result["consumed_at"] is None


def test_original_recording_time_immutable():

    original = create_meal({
        "consumed_date": "2026-12-15",
    })

    with pytest.raises(ValueError):

        correct_meal(
            {"logged_at": "2026-12-15T10:00:00Z"},
            original,
        )


def test_independent_date_basis_change_rejected():

    original = create_meal({
        "consumed_date": "2026-12-15",
    })

    with pytest.raises(ValueError):

        correct_meal(
            {"date_basis": "context_resolved"},
            original,
        )


def test_future_correction_rejected():

    original = create_meal({
        "consumed_date": "2026-12-15",
    })

    with pytest.raises(ValueError):

        correct_meal(
            {"consumed_date": "2026-12-17"},
            original,
        )


def test_unknown_nutrition_is_not_zero():

    result = create_meal({
        "consumed_date": "2026-12-15",
        "calories": None,
        "protein": None,
    })

    assert result["calories"] is None
    assert result["protein"] is None