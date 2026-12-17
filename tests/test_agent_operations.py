import json

import pytest

import database
import services
import agent_operations

from agent_tools import ToolContext, execute_tool


@pytest.fixture
def environment(tmp_path, monkeypatch):

    monkeypatch.setattr(
        database,
        "DB_NAME",
        str(tmp_path / "agent_operations_test.db")
    )

    database.init_db()

    user_a = services.register_user({
        "name": "Test User A"
    })

    user_b = services.register_user({
        "name": "Test User B"
    })

    return {
        "a": ToolContext(user_a["id"], 1001),
        "b": ToolContext(user_b["id"], 1002),
    }


def invoke(context, name, arguments=None):

    return execute_tool(
        context,
        name,
        json.dumps(
            arguments if arguments is not None else {}
        )
    )


def next_context(context, message_id):

    return ToolContext(
        context.user_id,
        message_id
    )


def read_records(context, resource):

    return services.list_user_records(
        resource,
        context.user_id
    )


def meal_payload():

    return {
        "meal": {
            "logged_at": "2026-12-16T12:30:00Z",
            "description": "200g chicken breast",
            "calories": 330,
            "protein": 62,
            "carbs": 0,
            "fat": 7,
            "confidence": 0.85,
        }
    }


def create_meal(context):

    result = invoke(
        context,
        "record_meal",
        meal_payload()
    )

    assert result["ok"], result

    return result["result"]["record"]


# ============================================================
# Profile updates
# ============================================================

def test_update_profile(environment):

    context = environment["a"]

    result = invoke(
        context,
        "update_profile",
        {
            "changes": {
                "height_cm": 175,
                "goal": "Build muscle",
            }
        }
    )

    assert result["ok"], result

    profile = services.get_user_profile(
        context.user_id
    )

    assert profile["height_cm"] == 175
    assert profile["goal"] == "Build muscle"
    assert profile["name"] == "Test User A"


def test_profile_update_is_idempotent(environment):

    context = environment["a"]

    payload = {
        "changes": {
            "goal": "Improve strength"
        }
    }

    first = invoke(
        context,
        "update_profile",
        payload
    )

    second = invoke(
        context,
        "update_profile",
        payload
    )

    assert first["ok"], first
    assert second["ok"], second
    assert second["result"]["replayed"] is True


@pytest.mark.parametrize(
    "field,value",
    [
        ("phone", "+447700900101"),
        ("handle", "another-user"),
        ("user_id", 999),
        ("operation_key", "fake-key"),
    ]
)
def test_reject_sensitive_profile_fields(
    environment,
    field,
    value
):

    result = invoke(
        environment["a"],
        "update_profile",
        {
            "changes": {
                field: value
            }
        }
    )

    assert result["ok"] is False


def test_profile_user_isolation(environment):

    first = environment["a"]
    second = environment["b"]

    result = invoke(
        first,
        "update_profile",
        {
            "changes": {
                "goal": "Build muscle"
            }
        }
    )

    assert result["ok"], result

    other_profile = services.get_user_profile(
        second.user_id
    )

    assert other_profile["goal"] is None


# ============================================================
# Body weight
# ============================================================

def test_record_body_weight(environment):

    context = environment["a"]

    result = invoke(
        context,
        "record_body_weight",
        {
            "date": "2026-12-16",
            "weight_kg": 75.5,
        }
    )

    assert result["ok"], result

    records = read_records(
        context,
        "body_metrics"
    )

    assert len(records) == 1
    assert records[0]["weight_kg"] == 75.5


def test_correct_same_day_weight(environment):

    context = environment["a"]

    first = invoke(
        context,
        "record_body_weight",
        {
            "date": "2026-12-16",
            "weight_kg": 75,
        }
    )

    second = invoke(
        next_context(context, 1003),
        "record_body_weight",
        {
            "date": "2026-12-16",
            "weight_kg": 74.5,
        }
    )

    assert first["ok"], first
    assert second["ok"], second

    records = read_records(
        context,
        "body_metrics"
    )

    assert len(records) == 1
    assert records[0]["weight_kg"] == 74.5


@pytest.mark.parametrize(
    "weight",
    [-1, 0, 1001]
)
def test_invalid_weight(environment, weight):

    context = environment["a"]

    result = invoke(
        context,
        "record_body_weight",
        {
            "date": "2026-12-16",
            "weight_kg": weight,
        }
    )

    assert result["ok"] is False

    assert read_records(
        context,
        "body_metrics"
    ) == []


# ============================================================
# Daily status
# ============================================================

def test_record_sleep(environment):

    context = environment["a"]

    result = invoke(
        context,
        "record_daily_status",
        {
            "date": "2026-12-16",
            "sleep_hours": 8,
        }
    )

    assert result["ok"], result

    records = read_records(
        context,
        "daily_status"
    )

    assert len(records) == 1
    assert records[0]["sleep_hours"] == 8
    assert records[0]["fatigue"] is None
    assert records[0]["recovery"] is None


def test_supplement_daily_status(environment):

    context = environment["a"]

    first = invoke(
        context,
        "record_daily_status",
        {
            "date": "2026-12-16",
            "sleep_hours": 8,
        }
    )

    second = invoke(
        next_context(context, 1003),
        "record_daily_status",
        {
            "date": "2026-12-16",
            "fatigue": 6,
            "recovery": 7,
        }
    )

    assert first["ok"], first
    assert second["ok"], second

    records = read_records(
        context,
        "daily_status"
    )

    assert len(records) == 1

    record = records[0]

    assert record["sleep_hours"] == 8
    assert record["fatigue"] == 6
    assert record["recovery"] == 7


@pytest.mark.parametrize(
    "changes",
    [
        {"sleep_hours": 25},
        {"sleep_hours": -1},
        {"fatigue": 11},
        {"recovery": 0},
    ]
)
def test_invalid_daily_status(
    environment,
    changes
):

    context = environment["a"]

    result = invoke(
        context,
        "record_daily_status",
        {
            "date": "2026-12-16",
            **changes,
        }
    )

    assert result["ok"] is False

    assert read_records(
        context,
        "daily_status"
    ) == []


# ============================================================
# Meals
# ============================================================

def test_record_meal(environment):

    context = environment["a"]

    record = create_meal(context)

    assert record["calories"] == 330
    assert record["protein"] == 62
    assert record["confidence"] == 0.85
    assert record["source"] == "text"


def test_meal_retry_does_not_duplicate(environment):

    context = environment["a"]

    create_meal(context)
    create_meal(context)

    records = read_records(
        context,
        "meals"
    )

    assert len(records) == 1


def test_changed_meal_retry_conflicts(environment):

    context = environment["a"]

    create_meal(context)

    payload = meal_payload()

    payload["meal"]["calories"] = 500

    result = invoke(
        context,
        "record_meal",
        payload
    )

    assert result["ok"] is False
    assert result["error"] == "operation_conflict"

    records = read_records(
        context,
        "meals"
    )

    assert len(records) == 1
    assert records[0]["calories"] == 330


def test_second_meal_new_message(environment):

    context = environment["a"]

    create_meal(context)

    result = invoke(
        next_context(context, 1003),
        "record_meal",
        {
            "meal": {
                "logged_at": "2026-12-16T18:00:00Z",
                "description": "Rice and beef",
                "calories": 700,
                "protein": 40,
            }
        }
    )

    assert result["ok"], result

    records = read_records(
        context,
        "meals"
    )

    assert len(records) == 2


def test_correct_meal(environment):

    context = environment["a"]

    meal = create_meal(context)

    result = invoke(
        next_context(context, 1003),
        "correct_meal",
        {
            "meal_id": meal["id"],
            "changes": {
                "calories": 350
            }
        }
    )

    assert result["ok"], result

    records = read_records(
        context,
        "meals"
    )

    assert len(records) == 1
    assert records[0]["calories"] == 350
    assert records[0]["protein"] == 62


def test_cross_user_meal_correction(environment):

    owner = environment["a"]
    other = environment["b"]

    meal = create_meal(owner)

    result = invoke(
        other,
        "correct_meal",
        {
            "meal_id": meal["id"],
            "changes": {
                "calories": 999
            }
        }
    )

    assert result["ok"] is False

    assert read_records(
        owner,
        "meals"
    )[0]["calories"] == 330

    assert read_records(
        other,
        "meals"
    ) == []


def test_unknown_nutrition_remains_null(environment):

    context = environment["a"]

    result = invoke(
        context,
        "record_meal",
        {
            "meal": {
                "logged_at": "2026-12-16T12:30:00Z",
                "description": "Homemade lunch",
            }
        }
    )

    assert result["ok"], result

    record = result["result"]["record"]

    assert record["calories"] is None
    assert record["protein"] is None
    assert record["carbs"] is None
    assert record["fat"] is None


# ============================================================
# Persistent operation recovery
# ============================================================

def test_completed_operations(environment):

    context = environment["a"]

    create_meal(context)

    status = invoke(
        context,
        "record_daily_status",
        {
            "date": "2026-12-16",
            "sleep_hours": 8,
        }
    )

    assert status["ok"], status

    result = invoke(
        context,
        "get_completed_operations"
    )

    assert result["ok"], result

    completed = result["result"]

    assert completed["count"] == 2

    assert {
        item["tool"]
        for item in completed["operations"]
    } == {
        "record_meal",
        "record_daily_status",
    }


def test_recovery_is_message_scoped(environment):

    context = environment["a"]

    create_meal(context)

    result = invoke(
        next_context(context, 1003),
        "get_completed_operations"
    )

    assert result["ok"]
    assert result["result"]["count"] == 0


def test_recovery_is_user_scoped(environment):

    create_meal(environment["a"])

    result = invoke(
        environment["b"],
        "get_completed_operations"
    )

    assert result["ok"]
    assert result["result"]["count"] == 0


def test_recovery_survives_reinitialisation(environment):

    context = environment["a"]

    create_meal(context)

    database.init_db()

    recovered_context = ToolContext(
        context.user_id,
        context.message_id
    )

    result = invoke(
        recovered_context,
        "get_completed_operations"
    )

    assert result["ok"]
    assert result["result"]["count"] == 1


# ============================================================
# Atomic rollback
# ============================================================

def test_operation_failure_rolls_back_meal(
    environment,
    monkeypatch
):

    context = environment["a"]

    def fail_save(*args, **kwargs):

        raise RuntimeError(
            "Simulated operation journal failure"
        )

    monkeypatch.setattr(
        agent_operations,
        "save_operation",
        fail_save
    )

    with pytest.raises(RuntimeError):

        invoke(
            context,
            "record_meal",
            meal_payload()
        )

    assert read_records(
        context,
        "meals"
    ) == []

    result = invoke(
        context,
        "get_completed_operations"
    )

    assert result["result"]["count"] == 0


# ============================================================
# Combined fitness records
# ============================================================

def test_combined_daily_summary(environment):

    context = environment["a"]

    weight = invoke(
        context,
        "record_body_weight",
        {
            "date": "2026-12-16",
            "weight_kg": 75,
        }
    )

    status = invoke(
        context,
        "record_daily_status",
        {
            "date": "2026-12-16",
            "sleep_hours": 8,
            "fatigue": 4,
        }
    )

    assert weight["ok"], weight
    assert status["ok"], status

    create_meal(context)

    result = invoke(
        context,
        "get_daily_summary",
        {
            "date": "2026-12-16"
        }
    )

    assert result["ok"], result

    summary = result["result"]

    assert summary["body_metrics"]["weight_kg"] == 75
    assert summary["daily_status"]["sleep_hours"] == 8
    assert summary["daily_status"]["fatigue"] == 4
    assert summary["nutrition"]["logged_calories"] == 330
    assert summary["nutrition"]["logged_protein_g"] == 62