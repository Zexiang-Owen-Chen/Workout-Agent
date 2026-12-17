import json

import pytest

import database
import services
import agent_operations

from agent_tools import (
    TOOLS,
    ToolContext,
    execute_tool,
)


@pytest.fixture
def context(tmp_path, monkeypatch):

    monkeypatch.setattr(
        database,
        "DB_NAME",
        str(tmp_path / "agent_meal_test.db"),
    )

    database.init_db()

    user = services.register_user({
        "name": "Meal Test User",
        "timezone": "Europe/London",
    })

    return ToolContext(
        user_id=user["id"],
        message_id=1001,
        tool_call_id="meal-test-call-1",
    )


def call_tool(context, name, arguments):

    return execute_tool(
        context,
        name,
        json.dumps(arguments),
    )


def collect_properties(node):

    properties = set()

    if isinstance(node, dict):

        if isinstance(node.get("properties"), dict):

            properties.update(
                node["properties"].keys()
            )

        for value in node.values():

            properties.update(
                collect_properties(value)
            )

    elif isinstance(node, list):

        for value in node:

            properties.update(
                collect_properties(value)
            )

    return properties


@pytest.mark.parametrize(
    "tool_name",
    ["record_meal", "correct_meal"],
)
def test_ai_schema_hides_recording_time(tool_name):

    definition = next(
        item
        for item in TOOLS
        if item["function"]["name"] == tool_name
    )

    properties = collect_properties(
        definition["function"]["parameters"]
    )

    assert "logged_at" not in properties
    assert "consumed_date" in properties
    assert "consumed_at" in properties
    assert "date_basis" in properties


def test_ai_cannot_supply_recording_time(context):

    result = call_tool(
        context,
        "record_meal",
        {
            "meal": {
                "description": "Chicken breast",
                "logged_at": "2026-01-01T12:00:00Z",
                "consumed_date": "2026-01-01",
            }
        },
    )

    assert result["ok"] is False
    assert result["error"] == "invalid_arguments"


def test_ai_cannot_modify_recording_time(context):

    result = call_tool(
        context,
        "correct_meal",
        {
            "meal_id": 1,
            "changes": {
                "logged_at": "2026-01-01T12:00:00Z",
            },
        },
    )

    assert result["ok"] is False
    assert result["error"] == "invalid_arguments"


@pytest.mark.parametrize(
    "basis",
    ["legacy_inferred", "legacy_unknown"],
)
def test_ai_cannot_supply_legacy_date_basis(
    context,
    basis,
):

    result = call_tool(
        context,
        "record_meal",
        {
            "meal": {
                "description": "Rice",
                "consumed_date": "2026-01-01",
                "date_basis": basis,
            }
        },
    )

    assert result["ok"] is False
    assert result["error"] == "invalid_arguments"


def test_ai_can_record_historical_meal(context):

    result = call_tool(
        context,
        "record_meal",
        {
            "meal": {
                "description": "Chicken breast",
                "consumed_date": "2026-01-01",
                "date_basis": "user_reported",
                "protein": 62,
            }
        },
    )

    assert result["ok"] is True

    record = result["result"]["record"]

    assert record["consumed_date"] == "2026-01-01"
    assert record["consumed_at"] is None
    assert record["logged_at"] is not None
    assert record["protein"] == 62
    assert record["calories"] is None


def test_ai_requires_consumption_date(context):

    result = call_tool(
        context,
        "record_meal",
        {
            "meal": {
                "description": "Rice",
            }
        },
    )

    assert result["ok"] is False


def test_ai_future_meal_rejected(context):

    result = call_tool(
        context,
        "record_meal",
        {
            "meal": {
                "description": "Rice",
                "consumed_date": "2099-01-01",
            }
        },
    )

    assert result["ok"] is False
    assert result["error"] == "invalid_data"


def test_ai_meal_retry_is_idempotent(context):

    arguments = {
        "meal": {
            "description": "Chicken breast",
            "consumed_date": "2026-01-01",
            "protein": 62,
        }
    }

    first = call_tool(
        context,
        "record_meal",
        arguments,
    )

    second = call_tool(
        context,
        "record_meal",
        arguments,
    )

    assert first["ok"] is True
    assert second["ok"] is True

    assert first["result"]["replayed"] is False
    assert second["result"]["replayed"] is True

    assert (
        first["result"]["record"]["id"]
        == second["result"]["record"]["id"]
    )

    assert (
        first["result"]["record"]["logged_at"]
        == second["result"]["record"]["logged_at"]
    )

    records = services.list_user_records(
        "meals",
        context.user_id,
    )

    assert len(records) == 1


def test_ai_corrects_historical_meal(context):

    created = call_tool(
        context,
        "record_meal",
        {
            "meal": {
                "description": "Chicken",
                "consumed_at": "2026-01-02T12:00:00Z",
                "protein": 40,
            }
        },
    )

    assert created["ok"] is True

    original = created["result"]["record"]

    correction_context = context.for_tool_call(
        "meal-correction-1"
    )

    corrected = call_tool(
        correction_context,
        "correct_meal",
        {
            "meal_id": original["id"],
            "changes": {
                "consumed_date": "2026-01-01",
                "protein": 62,
            },
        },
    )

    assert corrected["ok"] is True

    record = corrected["result"]["record"]

    assert record["id"] == original["id"]
    assert record["logged_at"] == original["logged_at"]
    assert record["consumed_date"] == "2026-01-01"
    assert record["consumed_at"] is None
    assert record["protein"] == 62
    assert record["description"] == "Chicken"


def test_daily_summary_uses_consumption_date(context):

    result = call_tool(
        context,
        "record_meal",
        {
            "meal": {
                "description": "Chicken and rice",
                "consumed_date": "2026-01-01",
                "calories": 600,
                "protein": 50,
            }
        },
    )

    assert result["ok"] is True

    summary = services.get_daily_summary(
        context.user_id,
        "2026-01-01",
    )

    nutrition = summary["nutrition"]

    assert nutrition["meal_count"] == 1
    assert nutrition["logged_calories"] == 600
    assert nutrition["logged_protein_g"] == 50
    assert nutrition["logged_carbs_g"] is None


def test_historical_meal_date_filter(context):

    result = call_tool(
        context,
        "record_meal",
        {
            "meal": {
                "description": "Chicken",
                "consumed_date": "2026-01-01",
            }
        },
    )

    assert result["ok"] is True

    query = call_tool(
        context,
        "query_records",
        {
            "resource": "meals",
            "filters": {
                "since": "2026-01-01",
                "until": "2026-01-01",
            },
        },
    )

    assert query["ok"] is True
    assert query["result"]["count"] == 1


def test_cross_user_meal_correction_rejected(context):

    other_user = services.register_user({
        "name": "Other User",
        "timezone": "Europe/London",
    })

    other_meal = agent_operations.record_meal(
        other_user["id"],
        "other-user-meal",
        {
            "description": "Private meal",
            "consumed_date": "2026-01-01",
        },
    )

    meal_id = other_meal["record"]["id"]

    result = call_tool(
        context,
        "correct_meal",
        {
            "meal_id": meal_id,
            "changes": {
                "protein": 100,
            },
        },
    )

    assert result["ok"] is False
    assert result["error"] == "record_not_found"


def test_legacy_internal_caller_remains_compatible(context):

    legacy_context = ToolContext(
        user_id=context.user_id,
        message_id=2001,
    )

    result = call_tool(
        legacy_context,
        "record_meal",
        {
            "meal": {
                "description": "Legacy meal",
                "logged_at": "2026-01-01T12:00:00Z",
            }
        },
    )

    assert result["ok"] is True

    record = result["result"]["record"]

    assert record["consumed_date"] == "2026-01-01"
    assert record["date_basis"] == "legacy_inferred"