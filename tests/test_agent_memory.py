import json

from types import SimpleNamespace

import pytest

import database
import services
import ai_agent
import memory_operations

from agent_tools import (
    TOOLS,
    WRITE_TOOLS,
    ToolContext,
    execute_tool,
)

from memory_context import (
    get_memory_context,
    add_memory_context,
)


@pytest.fixture
def environment(tmp_path, monkeypatch):

    monkeypatch.setattr(
        database,
        "DB_NAME",
        str(tmp_path / "agent_memory_test.db"),
    )

    database.init_db()

    user = services.register_user({
        "name": "Memory Test User",
    })

    other = services.register_user({
        "name": "Other User",
    })

    return {
        "user_id": user["id"],
        "other_user_id": other["id"],
    }


def create_context(user_id, content="Fitness information"):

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
            (user_id, content),
        )

        conn.commit()

        return ToolContext(
            user_id=user_id,
            message_id=cursor.lastrowid,
            tool_call_id="memory-test-call",
        )

    finally:

        conn.close()


def memory_payload(**changes):

    payload = {
        "category": "training",
        "memory_key": "preferred_training_time",
        "content": "Prefers training in the morning",
        "evidence_type": "user_reported",
    }

    payload.update(changes)

    return payload


def call_tool(context, name, arguments=None):

    return execute_tool(
        context,
        name,
        json.dumps(
            arguments if arguments is not None else {}
        ),
    )


def create_memory(environment, **changes):

    context = create_context(
        environment["user_id"],
        "I usually prefer training in the morning.",
    )

    result = call_tool(
        context,
        "remember",
        memory_payload(**changes),
    )

    assert result["ok"] is True

    return result["result"]["memory"]


def history_for(context, content):

    return [
        {
            "id": context.message_id,
            "user_id": context.user_id,
            "role": "user",
            "content": content,
        }
    ]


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


def final_response(text="Done."):

    return SimpleNamespace(
        content=text,
        tool_calls=None,
    )


def install_responses(monkeypatch, responses):

    remaining = iter(responses)

    requests = []

    def fake_request(messages, enable_tools):

        requests.append({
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

    return requests


# ============================================================
# Tool registration and permissions
# ============================================================

def test_memory_tools_registered():

    names = {
        tool["function"]["name"]
        for tool in TOOLS
    }

    assert {
        "query_memories",
        "remember",
        "revise_memory",
        "retract_memory",
    }.issubset(names)

    assert len(names) == 30


def test_memory_write_tools_registered():

    assert {
        "remember",
        "revise_memory",
        "retract_memory",
    }.issubset(WRITE_TOOLS)

    assert "query_memories" not in WRITE_TOOLS


@pytest.mark.parametrize(
    "field",
    [
        "user_id",
        "operation_key",
        "source_message_id",
        "supersedes_id",
    ],
)
def test_reserved_memory_fields_rejected(
    environment,
    field,
):

    context = create_context(
        environment["user_id"]
    )

    result = call_tool(
        context,
        "remember",
        memory_payload(**{field: 999}),
    )

    assert result["ok"] is False

    assert result["error"] == "invalid_arguments"


def test_agent_cannot_claim_observed_evidence(
    environment,
):

    context = create_context(
        environment["user_id"]
    )

    result = call_tool(
        context,
        "remember",
        memory_payload(
            evidence_type="observed",
        ),
    )

    assert result["ok"] is False

    assert result["error"] == "invalid_arguments"


def test_inference_requires_confidence(environment):

    context = create_context(
        environment["user_id"]
    )

    result = call_tool(
        context,
        "remember",
        memory_payload(
            evidence_type="inferred",
        ),
    )

    assert result["ok"] is False

    assert result["error"] == "invalid_arguments"


# ============================================================
# Memory tool execution
# ============================================================

def test_remember_tool(environment):

    memory = create_memory(environment)

    assert memory["user_id"] == environment["user_id"]

    assert memory["status"] == "active"

    assert memory["source_message_id"] is not None


def test_query_memory_tool(environment):

    original = create_memory(environment)

    context = create_context(
        environment["user_id"]
    )

    result = call_tool(
        context,
        "query_memories",
        {
            "category": "training",
        },
    )

    assert result["ok"] is True

    assert result["result"]["count"] == 1

    assert (
        result["result"]["memories"][0]["id"]
        == original["id"]
    )


def test_memory_tool_retry_is_idempotent(environment):

    context = create_context(
        environment["user_id"]
    )

    first = call_tool(
        context,
        "remember",
        memory_payload(),
    )

    second = call_tool(
        context,
        "remember",
        memory_payload(),
    )

    assert first["ok"] is True

    assert second["ok"] is True

    assert second["result"]["replayed"] is True

    assert (
        first["result"]["memory"]["id"]
        == second["result"]["memory"]["id"]
    )

    result = memory_operations.query_memories(
        environment["user_id"]
    )

    assert result["count"] == 1


def test_revise_memory_tool(environment):

    original = create_memory(environment)

    context = create_context(
        environment["user_id"],
        "Actually, I prefer training in the evening now.",
    )

    result = call_tool(
        context,
        "revise_memory",
        {
            **memory_payload(
                content="Prefers training in the evening",
            ),
            "expected_memory_id": original["id"],
        },
    )

    assert result["ok"] is True

    assert result["result"]["action"] == "revised"

    assert (
        result["result"]["memory"]["supersedes_id"]
        == original["id"]
    )


def test_retract_memory_tool(environment):

    original = create_memory(environment)

    context = create_context(
        environment["user_id"],
        "Please stop remembering my training time.",
    )

    result = call_tool(
        context,
        "retract_memory",
        {
            "memory_id": original["id"],
        },
    )

    assert result["ok"] is True

    assert result["result"]["action"] == "retracted"

    assert memory_operations.query_memories(
        environment["user_id"]
    )["count"] == 0


# ============================================================
# User isolation
# ============================================================

def test_cross_user_memory_query(environment):

    create_memory(environment)

    context = create_context(
        environment["other_user_id"]
    )

    result = call_tool(
        context,
        "query_memories",
    )

    assert result["ok"] is True

    assert result["result"]["count"] == 0


def test_cross_user_memory_revision(environment):

    original = create_memory(environment)

    context = create_context(
        environment["other_user_id"]
    )

    result = call_tool(
        context,
        "revise_memory",
        {
            **memory_payload(),
            "expected_memory_id": original["id"],
        },
    )

    assert result["ok"] is False

    assert result["error"] == "record_not_found"


def test_cross_user_memory_retraction(environment):

    original = create_memory(environment)

    context = create_context(
        environment["other_user_id"]
    )

    result = call_tool(
        context,
        "retract_memory",
        {
            "memory_id": original["id"],
        },
    )

    assert result["ok"] is False

    assert result["error"] == "record_not_found"


def test_invalid_source_context_rejected(environment):

    original_context = create_context(
        environment["user_id"]
    )

    invalid_context = ToolContext(
        user_id=environment["other_user_id"],
        message_id=original_context.message_id,
        tool_call_id="invalid-source",
    )

    result = call_tool(
        invalid_context,
        "remember",
        memory_payload(),
    )

    assert result["ok"] is False

    assert result["error"] == "record_not_found"


# ============================================================
# Automatic memory context
# ============================================================

def test_active_memory_loaded(environment):

    original = create_memory(environment)

    context = create_context(
        environment["user_id"]
    )

    result = get_memory_context(context)

    assert result["count"] == 1

    assert result["memories"][0]["id"] == original["id"]

    assert (
        result["memories"][0]["content"]
        == original["content"]
    )


def test_memory_context_excludes_other_users(environment):

    create_memory(environment)

    context = create_context(
        environment["other_user_id"]
    )

    result = get_memory_context(context)

    assert result["count"] == 0


def test_memory_context_excludes_superseded_records(
    environment,
):

    original = create_memory(environment)

    context = create_context(
        environment["user_id"]
    )

    revised = call_tool(
        context,
        "revise_memory",
        {
            **memory_payload(
                content="Prefers evening training",
            ),
            "expected_memory_id": original["id"],
        },
    )

    assert revised["ok"] is True

    result = get_memory_context(context)

    assert result["count"] == 1

    assert (
        result["memories"][0]["content"]
        == "Prefers evening training"
    )

    assert (
        result["memories"][0]["id"]
        != original["id"]
    )


def test_memory_context_excludes_retracted_records(
    environment,
):

    original = create_memory(environment)

    context = create_context(
        environment["user_id"]
    )

    result = call_tool(
        context,
        "retract_memory",
        {"memory_id": original["id"]},
    )

    assert result["ok"] is True

    assert get_memory_context(context)["count"] == 0


def test_memory_context_preserves_uncertainty(
    environment,
):

    create_memory(
        environment,
        evidence_type="inferred",
        confidence=0.65,
    )

    context = create_context(
        environment["user_id"]
    )

    result = get_memory_context(context)

    memory = result["memories"][0]

    assert memory["evidence_type"] == "inferred"

    assert memory["confidence"] == 0.65


def test_memory_context_injection(environment):

    create_memory(environment)

    context = create_context(
        environment["user_id"]
    )

    messages = [
        {
            "role": "system",
            "content": "Main instructions",
        },
        {
            "role": "user",
            "content": "What should I do tomorrow?",
        },
    ]

    add_memory_context(
        messages,
        context,
    )

    assert len(messages) == 4

    assert messages[0]["content"] == "Main instructions"

    assert "LONG-TERM MEMORY" in messages[1]["content"]

    assert (
        "Prefers training in the morning"
        in messages[2]["content"]
    )

    assert messages[-1]["role"] == "user"


def test_memory_context_record_limit(environment):

    for index in range(45):

        create_memory(
            environment,
            memory_key=f"preference_{index}",
        )

    context = create_context(
        environment["user_id"]
    )

    result = get_memory_context(context)

    assert result["count"] <= 40

    assert result["additional_memories_may_exist"] is True


def test_memory_context_character_limit(environment):

    for index in range(10):

        create_memory(
            environment,
            memory_key=f"long_preference_{index}",
            content="A" * 1900,
        )

    context = create_context(
        environment["user_id"]
    )

    result = get_memory_context(context)

    assert result["count"] < 10

    assert result["additional_memories_may_exist"] is True

    assert len(
        json.dumps(
            result["memories"],
            ensure_ascii=False,
            separators=(",", ":"),
        )
    ) <= 12002


# ============================================================
# Durable AI execution integration
# ============================================================

def test_agent_can_save_memory(
    environment,
    monkeypatch,
):

    content = "I always prefer morning workouts."

    context = create_context(
        environment["user_id"],
        content,
    )

    install_responses(
        monkeypatch,
        [
            tool_response(
                tool_call(
                    "remember-1",
                    "remember",
                    memory_payload(),
                )
            ),
            final_response("I'll keep that in mind."),
        ],
    )

    reply = ai_agent.generate_reply(
        history_for(context, content)
    )

    assert reply == "I'll keep that in mind."

    result = memory_operations.query_memories(
        environment["user_id"]
    )

    assert result["count"] == 1


def test_agent_receives_memory_in_new_conversation(
    environment,
    monkeypatch,
):

    create_memory(environment)

    content = "When should I train tomorrow?"

    context = create_context(
        environment["user_id"],
        content,
    )

    requests = install_responses(
        monkeypatch,
        [
            final_response(
                "A morning session would suit your preference."
            )
        ],
    )

    ai_agent.generate_reply(
        history_for(context, content)
    )

    assert len(requests) == 1

    assert any(
        "Prefers training in the morning"
        in message.get("content", "")
        for message in requests[0]["messages"]
        if message["role"] == "system"
    )


def test_agent_memory_survives_model_failure(
    environment,
    monkeypatch,
):

    content = "I prefer morning workouts."

    context = create_context(
        environment["user_id"],
        content,
    )

    history = history_for(
        context,
        content,
    )

    install_responses(
        monkeypatch,
        [
            tool_response(
                tool_call(
                    "remember-before-failure",
                    "remember",
                    memory_payload(),
                )
            ),
            RuntimeError("Simulated model failure"),
        ],
    )

    with pytest.raises(RuntimeError):

        ai_agent.generate_reply(history)

    assert memory_operations.query_memories(
        environment["user_id"]
    )["count"] == 1

    requests = install_responses(
        monkeypatch,
        [
            final_response("Preference saved."),
        ],
    )

    reply = ai_agent.generate_reply(history)

    assert reply == "Preference saved."

    assert memory_operations.query_memories(
        environment["user_id"]
    )["count"] == 1

    assert any(
        message["role"] == "tool"
        for message in requests[0]["messages"]
    )


def test_agent_duplicate_memory_calls_suppressed(
    environment,
    monkeypatch,
):

    content = "I prefer morning workouts."

    context = create_context(
        environment["user_id"],
        content,
    )

    requests = install_responses(
        monkeypatch,
        [
            tool_response(
                tool_call(
                    "first-memory-call",
                    "remember",
                    memory_payload(),
                ),
                tool_call(
                    "second-memory-call",
                    "remember",
                    memory_payload(),
                ),
            ),
            final_response(),
        ],
    )

    ai_agent.generate_reply(
        history_for(context, content)
    )

    assert memory_operations.query_memories(
        environment["user_id"]
    )["count"] == 1

    results = [
        json.loads(message["content"])
        for message in requests[-1]["messages"]
        if message["role"] == "tool"
    ]

    assert len(results) == 2

    assert results[0]["ok"] is True

    assert results[1]["duplicate_suppressed"] is True


def test_agent_retracted_memory_not_loaded_next_message(
    environment,
    monkeypatch,
):

    original = create_memory(environment)

    content = "Forget my preferred training time."

    context = create_context(
        environment["user_id"],
        content,
    )

    install_responses(
        monkeypatch,
        [
            tool_response(
                tool_call(
                    "retract-memory",
                    "retract_memory",
                    {"memory_id": original["id"]},
                )
            ),
            final_response(
                "I will stop using that preference."
            ),
        ],
    )

    ai_agent.generate_reply(
        history_for(context, content)
    )

    next_content = "Help me plan tomorrow."

    next_context = create_context(
        environment["user_id"],
        next_content,
    )

    requests = install_responses(
        monkeypatch,
        [final_response()],
    )

    ai_agent.generate_reply(
        history_for(
            next_context,
            next_content,
        )
    )

    assert not any(
        "Prefers training in the morning"
        in message.get("content", "")
        for message in requests[0]["messages"]
        if message["role"] == "system"
    )
