import json

from types import SimpleNamespace

import pytest

import database
import services
import ai_agent

from agent_execution import (
    load_or_create_execution,
    save_execution,
    get_pending_tool_calls,
)


@pytest.fixture
def environment(tmp_path, monkeypatch):

    monkeypatch.setattr(
        database,
        "DB_NAME",
        str(tmp_path / "agent_execution_test.db"),
    )

    database.init_db()

    user = services.register_user({
        "name": "Execution Test User"
    })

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
            VALUES (?, 'linq', 'user', ?)
            """,
            (
                user["id"],
                "Record my fitness activities.",
            ),
        )

        message_id = cursor.lastrowid

        conn.commit()

    finally:

        conn.close()

    history = [
        {
            "id": message_id,
            "user_id": user["id"],
            "role": "user",
            "content": "Record my fitness activities.",
        }
    ]

    return {
        "user_id": user["id"],
        "message_id": message_id,
        "history": history,
    }


def tool_call(call_id, name, arguments):

    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(
            name=name,
            arguments=json.dumps(arguments),
        ),
    )


def tool_response(*calls):

    return SimpleNamespace(
        content=None,
        tool_calls=list(calls),
    )


def final_response(text="Your records have been saved."):

    return SimpleNamespace(
        content=text,
        tool_calls=None,
    )


def install_responses(monkeypatch, responses):

    remaining = iter(responses)

    calls = []

    def fake_request(messages, enable_tools):

        calls.append({
            "messages": list(messages),
            "enable_tools": enable_tools,
        })

        response = next(remaining)

        if isinstance(response, Exception):
            raise response

        return response

    monkeypatch.setattr(
        ai_agent,
        "request_model",
        fake_request,
    )

    return calls


def meal_arguments(
    description="Chicken and rice",
    calories=600,
    consumed_at="2026-01-01T12:00:00Z",
):

    return {
        "meal": {
            "consumed_at": consumed_at,
            "date_basis": "user_reported",
            "description": description,
            "calories": calories,
        }
    }


def meal_call(
    call_id="meal_1",
    description="Chicken and rice",
    calories=600,
    consumed_at="2026-01-01T12:00:00Z",
):

    return tool_call(
        call_id,
        "record_meal",
        meal_arguments(
            description,
            calories,
            consumed_at,
        ),
    )


def read_meals(environment):

    return services.list_user_records(
        "meals",
        environment["user_id"],
    )


def read_execution(environment):

    return load_or_create_execution(
        environment["user_id"],
        environment["message_id"],
        [],
    )


# ============================================================
# Multiple operations in one message
# ============================================================

def test_multiple_meals(
    environment,
    monkeypatch,
):

    install_responses(
        monkeypatch,
        [
            tool_response(
                meal_call(
                    "breakfast",
                    "Oats and milk",
                    400,
                    "2026-01-01T08:00:00Z",
                ),
                meal_call(
                    "lunch",
                    "Chicken and rice",
                    600,
                    "2026-01-01T12:00:00Z",
                ),
            ),
            final_response(),
        ],
    )

    reply = ai_agent.generate_reply(
        environment["history"]
    )

    assert reply

    meals = read_meals(environment)

    assert len(meals) == 2

    assert sum(
        meal["calories"]
        for meal in meals
    ) == 1000

    assert {
        meal["consumed_at"]
        for meal in meals
    } == {
        "2026-01-01T08:00:00Z",
        "2026-01-01T12:00:00Z",
    }

    assert all(
        meal["consumed_date"] == "2026-01-01"
        for meal in meals
    )

    assert all(
        meal["date_basis"] == "user_reported"
        for meal in meals
    )


def test_multiple_workout_sessions(
    environment,
    monkeypatch,
):

    first = tool_call(
        "morning_workout",
        "record_workout",
        {
            "session": {
                "date": "2026-12-16",
                "started_at": "2026-12-16T07:00:00Z",
            },
            "sets": [
                {
                    "exercise_name": "Bench Press",
                    "weight_kg": 60,
                    "reps": 12,
                }
            ],
        },
    )

    second = tool_call(
        "evening_workout",
        "record_workout",
        {
            "session": {
                "date": "2026-12-16",
                "started_at": "2026-12-16T18:00:00Z",
            },
            "sets": [
                {
                    "exercise_name": "Squat",
                    "weight_kg": 100,
                    "reps": 8,
                }
            ],
        },
    )

    install_responses(
        monkeypatch,
        [
            tool_response(first, second),
            final_response(),
        ],
    )

    ai_agent.generate_reply(
        environment["history"]
    )

    sessions = services.list_user_records(
        "workout_sessions",
        environment["user_id"],
    )

    sets = services.list_user_records(
        "workout_sets",
        environment["user_id"],
    )

    assert len(sessions) == 2
    assert len(sets) == 2


# ============================================================
# Duplicate protection
# ============================================================

def test_duplicate_calls_are_suppressed(
    environment,
    monkeypatch,
):

    install_responses(
        monkeypatch,
        [
            tool_response(
                meal_call("first"),
                meal_call("duplicate"),
            ),
            final_response(),
        ],
    )

    ai_agent.generate_reply(
        environment["history"]
    )

    assert len(read_meals(environment)) == 1

    execution = read_execution(environment)

    results = [
        json.loads(message["content"])
        for message in execution["transcript"]
        if message["role"] == "tool"
    ]

    assert results[0]["ok"] is True

    assert results[1]["duplicate_suppressed"] is True


def test_duplicate_across_rounds(
    environment,
    monkeypatch,
):

    install_responses(
        monkeypatch,
        [
            tool_response(meal_call("first")),
            tool_response(meal_call("second")),
            final_response(),
        ],
    )

    ai_agent.generate_reply(
        environment["history"]
    )

    assert len(read_meals(environment)) == 1


def test_duplicate_call_ids_rejected(
    environment,
    monkeypatch,
):

    install_responses(
        monkeypatch,
        [
            tool_response(
                meal_call("same_id"),
                meal_call("same_id"),
            )
        ],
    )

    with pytest.raises(RuntimeError):

        ai_agent.generate_reply(
            environment["history"]
        )

    assert read_meals(environment) == []


# ============================================================
# Model interruption recovery
# ============================================================

def test_model_failure_after_write(
    environment,
    monkeypatch,
):

    install_responses(
        monkeypatch,
        [
            tool_response(meal_call()),
            RuntimeError("Simulated API failure"),
        ],
    )

    with pytest.raises(RuntimeError):

        ai_agent.generate_reply(
            environment["history"]
        )

    assert len(read_meals(environment)) == 1

    calls = install_responses(
        monkeypatch,
        [final_response()],
    )

    reply = ai_agent.generate_reply(
        environment["history"]
    )

    assert reply

    assert len(read_meals(environment)) == 1

    assert len(calls) == 1

    assert any(
        message["role"] == "tool"
        for message in calls[0]["messages"]
    )


# ============================================================
# Crash before database write
# ============================================================

def test_crash_before_tool_execution(
    environment,
    monkeypatch,
):

    install_responses(
        monkeypatch,
        [tool_response(meal_call())],
    )

    original_execute = ai_agent.execute_persisted_call

    def crash(*args, **kwargs):

        raise RuntimeError(
            "Simulated crash before tool execution"
        )

    monkeypatch.setattr(
        ai_agent,
        "execute_persisted_call",
        crash,
    )

    with pytest.raises(RuntimeError):

        ai_agent.generate_reply(
            environment["history"]
        )

    assert read_meals(environment) == []

    execution = read_execution(environment)

    pending = get_pending_tool_calls(
        execution["transcript"]
    )

    assert len(pending) == 1

    assert pending[0]["id"] == "meal_1"

    monkeypatch.setattr(
        ai_agent,
        "execute_persisted_call",
        original_execute,
    )

    install_responses(
        monkeypatch,
        [final_response()],
    )

    ai_agent.generate_reply(
        environment["history"]
    )

    assert len(read_meals(environment)) == 1


# ============================================================
# Crash after database commit
# ============================================================

def test_crash_after_database_commit(
    environment,
    monkeypatch,
):

    install_responses(
        monkeypatch,
        [tool_response(meal_call())],
    )

    original_save = ai_agent.save_execution

    def crash_after_commit(*args, **kwargs):

        transcript = kwargs["transcript"]

        if transcript[-1]["role"] == "tool":

            raise RuntimeError(
                "Simulated crash after business commit"
            )

        return original_save(
            *args,
            **kwargs,
        )

    monkeypatch.setattr(
        ai_agent,
        "save_execution",
        crash_after_commit,
    )

    with pytest.raises(RuntimeError):

        ai_agent.generate_reply(
            environment["history"]
        )

    assert len(read_meals(environment)) == 1

    original_meal = read_meals(environment)[0]

    execution = read_execution(environment)

    assert len(
        get_pending_tool_calls(
            execution["transcript"]
        )
    ) == 1

    monkeypatch.setattr(
        ai_agent,
        "save_execution",
        original_save,
    )

    install_responses(
        monkeypatch,
        [final_response()],
    )

    ai_agent.generate_reply(
        environment["history"]
    )

    assert len(read_meals(environment)) == 1

    recovered_meal = read_meals(environment)[0]

    assert recovered_meal["id"] == original_meal["id"]

    assert (
        recovered_meal["logged_at"]
        == original_meal["logged_at"]
    )

    execution = read_execution(environment)

    results = [
        json.loads(message["content"])
        for message in execution["transcript"]
        if message["role"] == "tool"
    ]

    assert results[-1]["ok"] is True

    assert results[-1]["result"]["replayed"] is True


# ============================================================
# Partial completion of multiple calls
# ============================================================

def test_resume_remaining_calls(
    environment,
    monkeypatch,
):

    install_responses(
        monkeypatch,
        [
            tool_response(
                meal_call(
                    "first",
                    "Breakfast",
                    400,
                ),
                meal_call(
                    "second",
                    "Lunch",
                    600,
                ),
            )
        ],
    )

    original_execute = ai_agent.execute_persisted_call

    def interrupt_second(context, call, transcript):

        if call["id"] == "second":

            raise RuntimeError(
                "Simulated interruption"
            )

        return original_execute(
            context,
            call,
            transcript,
        )

    monkeypatch.setattr(
        ai_agent,
        "execute_persisted_call",
        interrupt_second,
    )

    with pytest.raises(RuntimeError):

        ai_agent.generate_reply(
            environment["history"]
        )

    assert len(read_meals(environment)) == 1

    execution = read_execution(environment)

    pending = get_pending_tool_calls(
        execution["transcript"]
    )

    assert len(pending) == 1

    assert pending[0]["id"] == "second"

    monkeypatch.setattr(
        ai_agent,
        "execute_persisted_call",
        original_execute,
    )

    install_responses(
        monkeypatch,
        [final_response()],
    )

    ai_agent.generate_reply(
        environment["history"]
    )

    assert len(read_meals(environment)) == 2


# ============================================================
# Final reply recovery
# ============================================================

def test_saved_reply_reused(
    environment,
    monkeypatch,
):

    install_responses(
        monkeypatch,
        [
            tool_response(meal_call()),
            final_response("Meal saved."),
        ],
    )

    first = ai_agent.generate_reply(
        environment["history"]
    )

    def unexpected_request(*args, **kwargs):

        pytest.fail(
            "A completed execution must not call the model again"
        )

    monkeypatch.setattr(
        ai_agent,
        "request_model",
        unexpected_request,
    )

    second = ai_agent.generate_reply(
        environment["history"]
    )

    assert first == second == "Meal saved."

    assert len(read_meals(environment)) == 1


def test_crash_after_final_reply_saved(
    environment,
    monkeypatch,
):

    install_responses(
        monkeypatch,
        [
            tool_response(meal_call()),
            final_response("Meal saved."),
        ],
    )

    original_save = ai_agent.save_execution

    def crash_after_final(*args, **kwargs):

        revision = original_save(
            *args,
            **kwargs,
        )

        if kwargs.get("final_reply") is not None:

            raise RuntimeError(
                "Simulated crash after final reply commit"
            )

        return revision

    monkeypatch.setattr(
        ai_agent,
        "save_execution",
        crash_after_final,
    )

    with pytest.raises(RuntimeError):

        ai_agent.generate_reply(
            environment["history"]
        )

    monkeypatch.setattr(
        ai_agent,
        "save_execution",
        original_save,
    )

    def unexpected_request(*args, **kwargs):

        pytest.fail("Unexpected repeated model request")

    monkeypatch.setattr(
        ai_agent,
        "request_model",
        unexpected_request,
    )

    reply = ai_agent.generate_reply(
        environment["history"]
    )

    assert reply == "Meal saved."

    assert len(read_meals(environment)) == 1


# ============================================================
# Execution ownership and concurrency
# ============================================================

def test_cross_user_execution_rejected(environment):

    other = services.register_user({
        "name": "Other User"
    })

    with pytest.raises(RuntimeError):

        load_or_create_execution(
            other["id"],
            environment["message_id"],
            [],
        )


def test_nonexistent_message_rejected(environment):

    with pytest.raises(RuntimeError):

        load_or_create_execution(
            environment["user_id"],
            999999,
            [],
        )


def test_revision_conflict(environment):

    execution = read_execution(environment)

    revision = save_execution(
        user_id=environment["user_id"],
        message_id=environment["message_id"],
        transcript=[],
        expected_revision=execution["revision"],
    )

    assert revision == execution["revision"] + 1

    with pytest.raises(RuntimeError):

        save_execution(
            user_id=environment["user_id"],
            message_id=environment["message_id"],
            transcript=[],
            expected_revision=execution["revision"],
        )


def test_completed_execution_cannot_be_overwritten(
    environment,
):

    execution = read_execution(environment)

    revision = save_execution(
        user_id=environment["user_id"],
        message_id=environment["message_id"],
        transcript=[],
        expected_revision=execution["revision"],
        final_reply="Original reply",
    )

    with pytest.raises(RuntimeError):

        save_execution(
            user_id=environment["user_id"],
            message_id=environment["message_id"],
            transcript=[],
            expected_revision=revision,
            final_reply="Replacement reply",
        )

    recovered = read_execution(environment)

    assert recovered["final_reply"] == "Original reply"


# ============================================================
# Tool execution limits
# ============================================================

def test_tool_call_limit(
    environment,
    monkeypatch,
):

    monkeypatch.setattr(
        ai_agent,
        "MAX_TOTAL_TOOL_CALLS",
        1,
    )

    install_responses(
        monkeypatch,
        [
            tool_response(
                meal_call("first"),
                meal_call("second"),
            )
        ],
    )

    with pytest.raises(RuntimeError):

        ai_agent.generate_reply(
            environment["history"]
        )

    assert read_meals(environment) == []


def test_tool_round_limit(
    environment,
    monkeypatch,
):

    monkeypatch.setattr(
        ai_agent,
        "MAX_TOOL_ROUNDS",
        1,
    )

    calls = install_responses(
        monkeypatch,
        [
            tool_response(meal_call()),
            final_response(),
        ],
    )

    ai_agent.generate_reply(
        environment["history"]
    )

    assert calls[0]["enable_tools"] is True

    assert calls[1]["enable_tools"] is False

    assert len(read_meals(environment)) == 1