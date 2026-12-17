import json

import pytest

import database
import services

from agent_tools import (
    ToolContext,
    execute_tool,
    TOOLS,
    WRITE_TOOLS,
)

from goal_schemas import GoalTarget

from pydantic import ValidationError


@pytest.fixture
def environment(tmp_path, monkeypatch):

    monkeypatch.setattr(
        database,
        "DB_NAME",
        str(tmp_path / "goals_test.db"),
    )

    database.init_db()

    user_a = services.register_user({
        "name": "Goal User A",
        "goal": "Build muscle",
    })

    user_b = services.register_user({
        "name": "Goal User B",
    })

    return {
        "a": user_a["id"],
        "b": user_b["id"],
    }


def new_context(
    user_id,
    content="Confirmed fitness goal",
    call_id="goal-call",
):

    conn = database.get_connection()

    try:

        cursor = conn.execute(
            """
            INSERT INTO messages (
                user_id,
                channel,
                role,
                content
            )
            VALUES (?, 'test', 'user', ?)
            """,
            (user_id, content),
        )

        message_id = cursor.lastrowid

        conn.commit()

        return ToolContext(
            user_id,
            message_id,
            call_id,
        )

    finally:

        conn.close()


def invoke(context, name, arguments=None):

    return execute_tool(
        context,
        name,
        json.dumps(
            {} if arguments is None else arguments
        ),
    )


def successful(context, name, arguments=None):

    response = invoke(
        context,
        name,
        arguments,
    )

    assert response["ok"], response

    return response["result"]


def snapshot():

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

        result = {}

        for table in tables:

            name = table["name"]

            quoted = (
                '"'
                + name.replace('"', '""')
                + '"'
            )

            rows = conn.execute(
                f"SELECT * FROM {quoted}"
            ).fetchall()

            result[name] = sorted(
                json.dumps(
                    dict(row),
                    sort_keys=True,
                    ensure_ascii=False,
                )
                for row in rows
            )

        return result

    finally:

        conn.close()


def bench_goal():

    return {
        "description": "Bench press 80 kg for 8 reps",
        "priority": 8,
        "target": {
            "category": "strength",
            "metric": "exercise_weight_kg",
            "exercise_name": "Bench Press",
            "direction": "increase",
            "baseline_value": 60,
            "target_value": 80,
            "target_reps": 8,
        },
    }


def create_bench_goal(user_id):

    context = new_context(user_id)

    return successful(
        context,
        "create_goal",
        bench_goal(),
    )["goal"]


def revision_payload(goal, changes):

    return {
        "goal_id": goal["id"],
        "expected_revision": goal["revision"],
        "changes": changes,
    }


def test_goal_tool_registration():

    names = {
        tool["function"]["name"]
        for tool in TOOLS
    }

    assert {
        "query_goals",
        "create_goal",
        "revise_goal",
    }.issubset(names)

    assert "query_goals" not in WRITE_TOOLS

    assert "create_goal" in WRITE_TOOLS

    assert "revise_goal" in WRITE_TOOLS


def test_create_qualitative_goal(environment):

    context = new_context(environment["a"])

    result = successful(
        context,
        "create_goal",
        {
            "description": "Build muscle sustainably",
        },
    )

    goal = result["goal"]

    assert result["changed"] is True

    assert goal["status"] == "active"

    assert goal["priority"] is None

    assert goal["target"] is None

    assert len(goal["revision"]) == 64


def test_create_quantitative_goal(environment):

    goal = create_bench_goal(
        environment["a"]
    )

    assert goal["priority"] == 8

    assert goal["target"]["target_value"] == 80

    assert goal["target"]["target_reps"] == 8

    assert goal["target"]["baseline_value"] == 60

    assert goal["target"]["exercise_name"] == "Bench Press"


def test_multiple_goals_preserved(environment):

    user_id = environment["a"]

    first = create_bench_goal(user_id)

    second = successful(
        new_context(user_id),
        "create_goal",
        {
            "description": "Improve sleep",
            "target": {
                "category": "recovery",
                "metric": "sleep_hours",
                "target_min": 7,
                "target_max": 9,
            },
        },
    )["goal"]

    result = successful(
        new_context(user_id),
        "query_goals",
    )

    assert result["active_goal_count"] == 2

    assert {
        goal["id"]
        for goal in result["goals"]
    } == {
        first["id"],
        second["id"],
    }


def test_create_retry_is_idempotent(environment):

    context = new_context(environment["a"])

    first = successful(
        context,
        "create_goal",
        bench_goal(),
    )

    before = snapshot()

    second = successful(
        context,
        "create_goal",
        bench_goal(),
    )

    assert first["replayed"] is False

    assert second["replayed"] is True

    assert first["goal"] == second["goal"]

    assert snapshot() == before


def test_changed_retry_rejected(environment):

    context = new_context(environment["a"])

    successful(
        context,
        "create_goal",
        bench_goal(),
    )

    before = snapshot()

    payload = bench_goal()

    payload["priority"] = 10

    response = invoke(
        context,
        "create_goal",
        payload,
    )

    assert response["ok"] is False

    assert response["error"] == "operation_conflict"

    assert snapshot() == before


def test_duplicate_goal_new_message(environment):

    user_id = environment["a"]

    first = create_bench_goal(user_id)

    payload = bench_goal()

    payload["description"] = (
        "  BENCH PRESS 80 KG FOR 8 REPS  "
    )

    payload["priority"] = 10

    second = successful(
        new_context(user_id),
        "create_goal",
        payload,
    )

    assert second["changed"] is False

    assert second["action"] == "already_exists"

    assert second["goal"]["id"] == first["id"]

    assert second["goal"]["priority"] == 8


def test_revise_priority_preserves_target(environment):

    user_id = environment["a"]

    original = create_bench_goal(user_id)

    result = successful(
        new_context(user_id),
        "revise_goal",
        revision_payload(
            original,
            {"priority": 5},
        ),
    )

    updated = result["goal"]

    assert updated["priority"] == 5

    assert updated["target"] == original["target"]

    assert updated["description"] == original["description"]

    assert updated["id"] == original["id"]

    assert updated["revision"] != original["revision"]

    assert result["previous_goal"] == original


def test_revision_retry_is_idempotent(environment):

    user_id = environment["a"]

    goal = create_bench_goal(user_id)

    context = new_context(user_id)

    payload = revision_payload(
        goal,
        {"priority": 3},
    )

    first = successful(
        context,
        "revise_goal",
        payload,
    )

    before = snapshot()

    second = successful(
        context,
        "revise_goal",
        payload,
    )

    assert second["replayed"] is True

    assert first["goal"] == second["goal"]

    assert snapshot() == before


def test_stale_revision_rejected(environment):

    user_id = environment["a"]

    goal = create_bench_goal(user_id)

    successful(
        new_context(user_id),
        "revise_goal",
        revision_payload(
            goal,
            {"priority": 3},
        ),
    )

    context = new_context(user_id)

    before = snapshot()

    response = invoke(
        context,
        "revise_goal",
        revision_payload(
            goal,
            {"priority": 10},
        ),
    )

    assert response["ok"] is False

    assert response["error"] == "operation_conflict"

    assert snapshot() == before


def test_older_message_cannot_override_newer_decision(
    environment,
):

    user_id = environment["a"]

    goal = create_bench_goal(user_id)

    older = new_context(user_id)

    newer = new_context(user_id)

    updated = successful(
        newer,
        "revise_goal",
        revision_payload(
            goal,
            {"priority": 4},
        ),
    )["goal"]

    before = snapshot()

    response = invoke(
        older,
        "revise_goal",
        revision_payload(
            updated,
            {"priority": 9},
        ),
    )

    assert response["ok"] is False

    assert response["error"] == "operation_conflict"

    assert snapshot() == before


def test_goal_lifecycle(environment):

    user_id = environment["a"]

    goal = create_bench_goal(user_id)

    for status in (
        "paused",
        "active",
        "achieved",
        "active",
        "abandoned",
        "active",
    ):

        goal = successful(
            new_context(user_id),
            "revise_goal",
            revision_payload(
                goal,
                {"status": status},
            ),
        )["goal"]

        assert goal["status"] == status


def test_invalid_status_transition(environment):

    user_id = environment["a"]

    goal = create_bench_goal(user_id)

    goal = successful(
        new_context(user_id),
        "revise_goal",
        revision_payload(
            goal,
            {"status": "achieved"},
        ),
    )["goal"]

    context = new_context(user_id)

    before = snapshot()

    response = invoke(
        context,
        "revise_goal",
        revision_payload(
            goal,
            {"status": "paused"},
        ),
    )

    assert response["ok"] is False

    assert snapshot() == before


def test_clear_optional_goal_fields(environment):

    user_id = environment["a"]

    goal = create_bench_goal(user_id)

    updated = successful(
        new_context(user_id),
        "revise_goal",
        revision_payload(
            goal,
            {
                "priority": None,
                "target": None,
            },
        ),
    )["goal"]

    assert updated["priority"] is None

    assert updated["target"] is None

    assert updated["description"] == goal["description"]


@pytest.mark.parametrize(
    "changes",
    [
        {"description": None},
        {"status": None},
        {"priority": 0},
        {"priority": 11},
        {"status": "unknown"},
    ],
)
def test_invalid_revision_is_atomic(
    environment,
    changes,
):

    user_id = environment["a"]

    goal = create_bench_goal(user_id)

    context = new_context(user_id)

    before = snapshot()

    response = invoke(
        context,
        "revise_goal",
        revision_payload(goal, changes),
    )

    assert response["ok"] is False

    assert snapshot() == before


def test_cross_user_goal_read(environment):

    create_bench_goal(environment["a"])

    result = successful(
        new_context(environment["b"]),
        "query_goals",
        {"status": None},
    )

    assert result["goals"] == []

    assert result["active_goal_count"] == 0


def test_cross_user_goal_revision(environment):

    goal = create_bench_goal(environment["a"])

    context = new_context(environment["b"])

    before = snapshot()

    response = invoke(
        context,
        "revise_goal",
        revision_payload(
            goal,
            {"priority": 10},
        ),
    )

    assert response["ok"] is False

    assert response["error"] == "record_not_found"

    assert snapshot() == before


@pytest.mark.parametrize(
    "tool",
    [
        "query_goals",
        "create_goal",
        "get_training_analysis",
        "get_nutrition_analysis",
        "get_recovery_analysis",
        "get_integrated_analysis",
    ],
)
def test_foreign_source_message_rejected(
    environment,
    tool,
):

    foreign = new_context(environment["b"])

    forged = ToolContext(
        environment["a"],
        foreign.message_id,
        "forged-context",
    )

    arguments = (
        bench_goal()
        if tool == "create_goal"
        else {}
    )

    before = snapshot()

    response = invoke(
        forged,
        tool,
        arguments,
    )

    assert response["ok"] is False

    assert snapshot() == before


@pytest.mark.parametrize(
    "field",
    [
        "user_id",
        "source_message_id",
        "operation_key",
    ],
)
def test_reserved_goal_arguments(
    environment,
    field,
):

    context = new_context(environment["a"])

    payload = bench_goal()

    payload["target"][field] = 999

    before = snapshot()

    response = invoke(
        context,
        "create_goal",
        payload,
    )

    assert response["ok"] is False

    assert response["error"] == "invalid_arguments"

    assert snapshot() == before


def test_profile_goal_bypass_blocked(environment):

    context = new_context(environment["a"])

    before = snapshot()

    response = invoke(
        context,
        "update_profile",
        {
            "changes": {
                "goal": "Replace every existing goal",
            },
        },
    )

    assert response["ok"] is False

    assert snapshot() == before


def test_query_goals_read_only(environment):

    user_id = environment["a"]

    create_bench_goal(user_id)

    context = new_context(user_id)

    before = snapshot()

    result = successful(
        context,
        "query_goals",
    )

    assert result["count"] == 1

    assert snapshot() == before


def test_legacy_goal_requires_confirmation(environment):

    result = successful(
        new_context(environment["a"]),
        "query_goals",
    )

    assert result["goals"] == []

    assert result["legacy_profile_goal"] == "Build muscle"

    assert result["legacy_goal_requires_confirmation"] is True


def test_goal_priority_order_and_pagination(environment):

    user_id = environment["a"]

    for description, priority in (
        ("Goal low", 2),
        ("Goal unknown", None),
        ("Goal high", 10),
        ("Goal medium", 5),
    ):

        successful(
            new_context(user_id),
            "create_goal",
            {
                "description": description,
                "priority": priority,
            },
        )

    context = new_context(user_id)

    first = successful(
        context,
        "query_goals",
        {"limit": 2},
    )

    second = successful(
        context,
        "query_goals",
        {"limit": 2, "offset": 2},
    )

    assert first["has_more"] is True

    assert second["has_more"] is False

    assert [
        goal["priority"]
        for goal in first["goals"] + second["goals"]
    ] == [10, 5, 2, None]


@pytest.mark.parametrize(
    "target",
    [
        {"target_value": 80},

        {
            "metric": "exercise_weight_kg",
            "target_value": 80,
        },

        {
            "metric": "body_weight_kg",
            "target_value": -1,
        },

        {
            "metric": "sleep_hours",
            "target_value": 25,
        },

        {
            "metric": "body_fat_percentage",
            "target_value": 101,
        },

        {
            "metric": "other",
            "target_value": 10,
        },

        {
            "metric": "sleep_hours",
            "target_min": 9,
            "target_max": 7,
        },

        {
            "metric": "sleep_hours",
            "target_min": 7,
            "target_max": 9,
            "target_value": 6,
        },

        {
            "metric": "body_weight_kg",
            "baseline_date": "2027-01-01",
            "target_date": "2026-12-01",
        },

        {
            "metric": "body_weight_kg",
            "target_reps": 12,
        },

        {
            "constraints": ["   "],
        },
    ],
)
def test_invalid_goal_targets(target):

    with pytest.raises(ValidationError):

        GoalTarget.model_validate(target)


def test_goal_constraints_normalised():

    target = GoalTarget.model_validate({
        "constraints": [
            "  Avoid unnecessary fatigue  ",
            "Avoid unnecessary fatigue",
            "Train sustainably",
        ],
    })

    assert target.constraints == [
        "Avoid unnecessary fatigue",
        "Train sustainably",
    ]


@pytest.mark.parametrize(
    "tool",
    [
        "get_training_analysis",
        "get_nutrition_analysis",
        "get_recovery_analysis",
        "get_integrated_analysis",
    ],
)
def test_analysis_tools_empty_database_read_only(
    environment,
    tool,
):

    context = new_context(environment["a"])

    before = snapshot()

    result = successful(
        context,
        tool,
        {
            "days": 28,
            "end_date": "2026-12-16",
        },
    )

    assert isinstance(result, dict)

    json.dumps(result, allow_nan=False)

    assert snapshot() == before


@pytest.mark.parametrize(
    "tool",
    [
        "get_training_analysis",
        "get_nutrition_analysis",
        "get_recovery_analysis",
        "get_integrated_analysis",
    ],
)
@pytest.mark.parametrize(
    "days",
    [0, -1, 366],
)
def test_invalid_analysis_window(
    environment,
    tool,
    days,
):

    context = new_context(environment["a"])

    before = snapshot()

    response = invoke(
        context,
        tool,
        {"days": days},
    )

    assert response["ok"] is False

    assert snapshot() == before