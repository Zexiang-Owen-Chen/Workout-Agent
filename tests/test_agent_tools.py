import json
import inspect

import pytest

import database
import services

from agent_tools import (
    TOOLS,
    TOOL_MODELS,
    TOOL_HANDLERS,
    TOOL_DESCRIPTIONS,
    WRITE_TOOLS,
    NO_ARGUMENT_TOOLS,
    ToolContext,
    execute_tool,
)


EXPECTED_READ_TOOLS = {
    "search_science",
    "get_preferences",
    "get_user_profile",
    "get_current_time",
    "get_daily_summary",
    "query_records",
    "get_completed_operations",
    "query_memories",
    "query_goals",
    "get_training_analysis",
    "get_nutrition_analysis",
    "get_recovery_analysis",
    "get_integrated_analysis",
}


EXPECTED_WRITE_TOOLS = {
    "update_preferences",
    "record_workout",
    "correct_workout",
    "update_profile",
    "record_body_weight",
    "record_daily_status",
    "record_meal",
    "correct_meal",
    "remember",
    "revise_memory",
    "retract_memory",
    "create_goal",
    "revise_goal",
}


EXPECTED_TOOLS = (
    EXPECTED_READ_TOOLS
    | EXPECTED_WRITE_TOOLS
)


EXPECTED_NO_ARGUMENT_TOOLS = {
    "get_user_profile",
    "get_current_time",
    "get_completed_operations",
}


FORBIDDEN_PROPERTIES = {
    "user_id",
    "operation_key",
    "phone",
    "handle",
    "image_url",
    "source",
    "source_message_id",
    "supersedes_id",
}


@pytest.fixture
def environment(tmp_path, monkeypatch):

    monkeypatch.setattr(
        database,
        "DB_NAME",
        str(tmp_path / "agent_test.db"),
    )

    database.init_db()

    user_a = services.register_user({
        "name": "Test User A",
        "goal": "Build muscle",
    })

    user_b = services.register_user({
        "name": "Test User B",
        "goal": "Improve strength",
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
        ),
    )


def workout_payload():

    return {
        "session": {
            "date": "2026-12-16",
        },
        "sets": [
            {
                "exercise_name": "Bench Press",
                "weight_kg": 60,
                "reps": 12,
            }
            for _ in range(4)
        ],
    }


def create_workout(context):

    result = invoke(
        context,
        "record_workout",
        workout_payload(),
    )

    assert result["ok"], result

    return result["result"]


def collect_schema_properties(node):

    names = set()

    if isinstance(node, dict):

        properties = node.get("properties")

        if isinstance(properties, dict):

            names.update(properties)

        for value in node.values():

            names.update(
                collect_schema_properties(value)
            )

    elif isinstance(node, list):

        for value in node:

            names.update(
                collect_schema_properties(value)
            )

    return names


def validate_required_properties(node):

    if isinstance(node, dict):

        if "required" in node:

            properties = node.get(
                "properties",
                {},
            )

            assert set(node["required"]).issubset(
                properties
            )

        for value in node.values():

            validate_required_properties(value)

    elif isinstance(node, list):

        for value in node:

            validate_required_properties(value)


def database_snapshot():

    conn = database.get_connection()

    try:

        tables = conn.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
                AND name NOT LIKE 'sqlite_%'
            ORDER BY name
            """
        ).fetchall()

        snapshot = {}

        for table in tables:

            name = table["name"]

            quoted_name = (
                '"' + name.replace('"', '""') + '"'
            )

            rows = conn.execute(
                f"SELECT * FROM {quoted_name}"
            ).fetchall()

            snapshot[name] = sorted(
                json.dumps(
                    dict(row),
                    sort_keys=True,
                    ensure_ascii=False,
                )
                for row in rows
            )

        return snapshot

    finally:

        conn.close()


# ============================================================
# Tool configuration and contract validation
# ============================================================

def test_tool_definitions():

    names = [
        tool["function"]["name"]
        for tool in TOOLS
    ]

    assert len(names) == len(EXPECTED_TOOLS)

    assert len(names) == len(set(names))

    assert set(names) == EXPECTED_TOOLS

    for tool in TOOLS:

        assert tool["type"] == "function"

        function = tool["function"]

        assert isinstance(
            function["description"],
            str,
        )

        assert function["description"].strip()

        parameters = function["parameters"]

        assert parameters["type"] == "object"

        properties = collect_schema_properties(
            parameters
        )

        assert not (
            properties & FORBIDDEN_PROPERTIES
        ), function["name"]

        validate_required_properties(
            parameters
        )


def test_tool_registries_are_consistent():

    assert set(TOOL_MODELS) == EXPECTED_TOOLS

    assert set(TOOL_HANDLERS) == EXPECTED_TOOLS

    assert set(TOOL_DESCRIPTIONS) == EXPECTED_TOOLS

    for name in EXPECTED_TOOLS:

        assert callable(TOOL_HANDLERS[name])

        assert callable(
            TOOL_MODELS[name].model_validate
        )


def test_read_write_classification():

    assert WRITE_TOOLS == EXPECTED_WRITE_TOOLS

    assert not (
        EXPECTED_READ_TOOLS & WRITE_TOOLS
    )

    assert (
        EXPECTED_READ_TOOLS | WRITE_TOOLS
    ) == EXPECTED_TOOLS


def test_no_argument_tool_classification():

    assert (
        NO_ARGUMENT_TOOLS
        == EXPECTED_NO_ARGUMENT_TOOLS
    )

    assert NO_ARGUMENT_TOOLS.issubset(
        EXPECTED_READ_TOOLS
    )


def test_handler_signatures_match_dispatcher():

    for name, handler in TOOL_HANDLERS.items():

        signature = inspect.signature(handler)

        if name in NO_ARGUMENT_TOOLS:

            signature.bind(object())

        else:

            signature.bind(
                object(),
                object(),
            )


def test_tool_definitions_are_json_serialisable():

    encoded = json.dumps(
        TOOLS,
        allow_nan=False,
    )

    decoded = json.loads(encoded)

    assert decoded == TOOLS


def test_meal_tools_exclude_server_timestamp():

    for tool in TOOLS:

        function = tool["function"]

        if function["name"] in {
            "record_meal",
            "correct_meal",
        }:

            properties = collect_schema_properties(
                function["parameters"]
            )

            assert "logged_at" not in properties

            assert "consumed_date" in properties

            assert "consumed_at" in properties


def test_memory_tools_exclude_server_identity():

    for tool in TOOLS:

        function = tool["function"]

        if function["name"] in {
            "remember",
            "revise_memory",
            "retract_memory",
            "query_memories",
        }:

            properties = collect_schema_properties(
                function["parameters"]
            )

            assert "user_id" not in properties

            assert "source_message_id" not in properties

            assert "supersedes_id" not in properties


def test_unknown_tool(environment):

    before = database_snapshot()

    result = invoke(
        environment["a"],
        "delete_database",
    )

    assert result["ok"] is False

    assert result["error"] == "unknown_tool"

    assert database_snapshot() == before


# ============================================================
# Identity and read operations
# ============================================================

def test_get_profile(environment):

    result = invoke(
        environment["a"],
        "get_user_profile",
    )

    assert result["ok"]

    assert result["result"]["name"] == "Test User A"

    assert result["result"]["goal"] == "Build muscle"


def test_profile_excludes_contact_information(environment):

    result = invoke(
        environment["a"],
        "get_user_profile",
    )

    assert result["ok"]

    profile = result["result"]

    assert "phone" not in profile

    assert "handle" not in profile


def test_current_time(environment):

    result = invoke(
        environment["a"],
        "get_current_time",
    )

    assert result["ok"]

    assert (
        result["result"]["timezone"]
        == "Europe/London"
    )

    assert result["result"]["utc_time"].endswith("Z")

    assert result["result"]["local_date"]


def test_empty_daily_summary(environment):

    result = invoke(
        environment["a"],
        "get_daily_summary",
        {"date": "2026-12-16"},
    )

    assert result["ok"]

    summary = result["result"]

    assert summary["workout"]["set_count"] == 0

    assert summary["nutrition"]["meal_count"] == 0

    assert summary["nutrition"]["logged_calories"] is None

    assert summary["body_metrics"] is None

    assert summary["daily_status"] is None


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("get_user_profile", {}),
        ("get_current_time", {}),
        (
            "get_daily_summary",
            {"date": "2026-12-16"},
        ),
        (
            "query_records",
            {"resource": "workout_sets"},
        ),
        ("get_completed_operations", {}),
    ],
)
def test_read_tools_do_not_modify_database(
    environment,
    name,
    arguments,
):

    create_workout(environment["a"])

    before = database_snapshot()

    result = invoke(
        environment["a"],
        name,
        arguments,
    )

    assert result["ok"], result

    assert database_snapshot() == before


# ============================================================
# Workout recording
# ============================================================

def test_record_four_sets(environment):

    context = environment["a"]

    create_workout(context)

    result = invoke(
        context,
        "query_records",
        {"resource": "workout_sets"},
    )

    assert result["ok"]

    records = result["result"]["records"]

    assert len(records) == 4

    assert len({
        record["session_id"]
        for record in records
    }) == 1

    assert {
        record["set_number"]
        for record in records
    } == {1, 2, 3, 4}

    for record in records:

        assert record["weight_kg"] == 60

        assert record["reps"] == 12

        assert record["rpe"] is None


def test_workout_daily_summary(environment):

    context = environment["a"]

    create_workout(context)

    result = invoke(
        context,
        "get_daily_summary",
        {"date": "2026-12-16"},
    )

    assert result["ok"]

    workout = result["result"]["workout"]

    assert workout["session_count"] == 1

    assert workout["set_count"] == 4

    assert workout["logged_reps"] == 48

    assert workout["logged_volume_kg"] == 2880


def test_workout_retry_is_idempotent(environment):

    context = environment["a"]

    first = create_workout(context)

    before = database_snapshot()

    second = create_workout(context)

    assert first["replayed"] is False

    assert second["replayed"] is True

    assert database_snapshot() == before

    records = services.list_user_records(
        "workout_sets",
        context.user_id,
    )

    assert len(records) == 4


def test_changed_retry_does_not_duplicate(environment):

    context = environment["a"]

    create_workout(context)

    before = database_snapshot()

    payload = workout_payload()

    payload["sets"][0]["weight_kg"] = 65

    result = invoke(
        context,
        "record_workout",
        payload,
    )

    assert result["ok"] is False

    assert result["error"] == "operation_conflict"

    assert database_snapshot() == before

    records = services.list_user_records(
        "workout_sets",
        context.user_id,
    )

    assert len(records) == 4

    assert all(
        record["weight_kg"] == 60
        for record in records
    )


def test_append_from_new_message(environment):

    context = environment["a"]

    create_workout(context)

    sessions = services.list_user_records(
        "workout_sessions",
        context.user_id,
    )

    next_message = ToolContext(
        context.user_id,
        1003,
    )

    result = invoke(
        next_message,
        "record_workout",
        {
            "session_id": sessions[0]["id"],
            "sets": [
                {
                    "exercise_name": "Bench Press",
                    "weight_kg": 60,
                    "reps": 10,
                }
            ],
        },
    )

    assert result["ok"], result

    records = services.list_user_records(
        "workout_sets",
        context.user_id,
    )

    assert len(records) == 5

    records.sort(
        key=lambda record: record["set_number"]
    )

    assert [
        record["reps"]
        for record in records
    ] == [12, 12, 12, 12, 10]

    assert all(
        record["session_id"] == sessions[0]["id"]
        for record in records
    )


# ============================================================
# Contextual corrections
# ============================================================

def test_correct_last_two_sets(environment):

    context = environment["a"]

    create_workout(context)

    records = services.list_user_records(
        "workout_sets",
        context.user_id,
    )

    records.sort(
        key=lambda record: record["set_number"]
    )

    correction_context = ToolContext(
        context.user_id,
        1004,
    )

    result = invoke(
        correction_context,
        "correct_workout",
        {
            "session_id": records[0]["session_id"],
            "sets": [
                {
                    "set_id": record["id"],
                    "changes": {
                        "reps": 10,
                    },
                }
                for record in records[-2:]
            ],
        },
    )

    assert result["ok"], result

    updated = services.list_user_records(
        "workout_sets",
        context.user_id,
    )

    updated.sort(
        key=lambda record: record["set_number"]
    )

    assert [
        record["reps"]
        for record in updated
    ] == [12, 12, 10, 10]

    assert all(
        record["weight_kg"] == 60
        for record in updated
    )

    assert [
        record["id"]
        for record in updated
    ] == [
        record["id"]
        for record in records
    ]

    for original, corrected in zip(
        records,
        updated,
    ):

        assert (
            original["session_id"]
            == corrected["session_id"]
        )

        assert (
            original["exercise_id"]
            == corrected["exercise_id"]
        )

        assert (
            original["set_number"]
            == corrected["set_number"]
        )

        assert original["rpe"] == corrected["rpe"]

    summary = invoke(
        context,
        "get_daily_summary",
        {"date": "2026-12-16"},
    )

    assert summary["ok"]

    workout = summary["result"]["workout"]

    assert workout["logged_reps"] == 44

    assert workout["logged_volume_kg"] == 2640


# ============================================================
# User isolation
# ============================================================

def test_cross_user_read_isolation(environment):

    create_workout(environment["a"])

    result = invoke(
        environment["b"],
        "query_records",
        {"resource": "workout_sets"},
    )

    assert result["ok"]

    assert result["result"]["records"] == []


def test_cross_user_session_append(environment):

    owner = environment["a"]

    other = environment["b"]

    create_workout(owner)

    sessions = services.list_user_records(
        "workout_sessions",
        owner.user_id,
    )

    before = database_snapshot()

    result = invoke(
        other,
        "record_workout",
        {
            "session_id": sessions[0]["id"],
            "sets": [
                {
                    "exercise_name": "Bench Press",
                    "weight_kg": 80,
                    "reps": 10,
                }
            ],
        },
    )

    assert result["ok"] is False

    assert database_snapshot() == before

    assert len(
        services.list_user_records(
            "workout_sets",
            owner.user_id,
        )
    ) == 4


def test_cross_user_correction(environment):

    owner = environment["a"]

    other = environment["b"]

    create_workout(owner)

    records = services.list_user_records(
        "workout_sets",
        owner.user_id,
    )

    before = database_snapshot()

    result = invoke(
        other,
        "correct_workout",
        {
            "session_id": records[0]["session_id"],
            "sets": [
                {
                    "set_id": records[0]["id"],
                    "changes": {
                        "weight_kg": 100,
                    },
                }
            ],
        },
    )

    assert result["ok"] is False

    assert database_snapshot() == before

    unchanged = services.list_user_records(
        "workout_sets",
        owner.user_id,
    )

    assert all(
        record["weight_kg"] == 60
        for record in unchanged
    )


def test_mixed_owner_correction_is_atomic(environment):

    owner = environment["a"]

    other = environment["b"]

    create_workout(owner)

    create_workout(other)

    owner_sets = services.list_user_records(
        "workout_sets",
        owner.user_id,
    )

    other_sets = services.list_user_records(
        "workout_sets",
        other.user_id,
    )

    context = ToolContext(
        owner.user_id,
        2001,
        "mixed-owner-correction",
    )

    before = database_snapshot()

    result = invoke(
        context,
        "correct_workout",
        {
            "session_id": owner_sets[0]["session_id"],
            "sets": [
                {
                    "set_id": owner_sets[0]["id"],
                    "changes": {
                        "weight_kg": 65,
                    },
                },
                {
                    "set_id": other_sets[0]["id"],
                    "changes": {
                        "weight_kg": 100,
                    },
                },
            ],
        },
    )

    assert result["ok"] is False

    assert database_snapshot() == before


# ============================================================
# Argument validation
# ============================================================

@pytest.mark.parametrize(
    "arguments",
    [
        {"user_id": 999},
        {"operation_key": "model-generated-key"},
        {"unexpected_field": True},
    ],
)
def test_reject_reserved_arguments(
    environment,
    arguments,
):

    before = database_snapshot()

    result = invoke(
        environment["a"],
        "get_user_profile",
        arguments,
    )

    assert result["ok"] is False

    assert result["error"] == "invalid_arguments"

    assert database_snapshot() == before


@pytest.mark.parametrize(
    "field",
    sorted(FORBIDDEN_PROPERTIES),
)
def test_nested_reserved_arguments_rejected(
    environment,
    field,
):

    context = ToolContext(
        environment["a"].user_id,
        3001,
        "nested-reserved-field",
    )

    payload = workout_payload()

    payload["sets"][0][field] = "forbidden"

    before = database_snapshot()

    result = invoke(
        context,
        "record_workout",
        payload,
    )

    assert result["ok"] is False

    assert result["error"] == "invalid_arguments"

    assert database_snapshot() == before


@pytest.mark.parametrize(
    "raw_arguments",
    [
        "invalid JSON",
        "[]",
        "null",
        '"text"',
    ],
)
def test_reject_invalid_json(
    environment,
    raw_arguments,
):

    before = database_snapshot()

    result = execute_tool(
        environment["a"],
        "get_user_profile",
        raw_arguments,
    )

    assert result["ok"] is False

    assert result["error"] == "invalid_arguments"

    assert database_snapshot() == before


def test_reject_invalid_workout(environment):

    payload = workout_payload()

    payload["sets"][0]["weight_kg"] = -60

    before = database_snapshot()

    result = invoke(
        environment["a"],
        "record_workout",
        payload,
    )

    assert result["ok"] is False

    assert database_snapshot() == before

    records = services.list_user_records(
        "workout_sets",
        environment["a"].user_id,
    )

    assert records == []


def test_invalid_last_set_does_not_save_partial_workout(
    environment,
):

    payload = workout_payload()

    payload["sets"][-1]["reps"] = -1

    before = database_snapshot()

    result = invoke(
        environment["a"],
        "record_workout",
        payload,
    )

    assert result["ok"] is False

    assert database_snapshot() == before


def test_reject_invalid_date(environment):

    result = invoke(
        environment["a"],
        "get_daily_summary",
        {"date": "2026-02-30"},
    )

    assert result["ok"] is False


def test_reject_unauthorised_resource(environment):

    result = invoke(
        environment["a"],
        "query_records",
        {"resource": "users"},
    )

    assert result["ok"] is False
EXPECTED_TOOLS.update({
    "query_videos",
    "analyse_video",
    "get_video_analysis",
    "cancel_video_analysis",
})

EXPECTED_WRITE_TOOLS.update({
    "analyse_video",
    "cancel_video_analysis",
})

EXPECTED_READ_TOOLS.update({
    "query_videos",
    "get_video_analysis",
})
