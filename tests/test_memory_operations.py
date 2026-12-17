import pytest

import database
import services
import memory_operations

from pydantic import ValidationError


@pytest.fixture
def environment(tmp_path, monkeypatch):

    monkeypatch.setattr(
        database,
        "DB_NAME",
        str(tmp_path / "memory_test.db"),
    )

    database.init_db()

    first_user = services.register_user({
        "name": "First User",
    })

    second_user = services.register_user({
        "name": "Second User",
    })

    return {
        "user_id": first_user["id"],
        "other_user_id": second_user["id"],
    }


def create_message(
    user_id,
    content="User-provided fitness information",
    role="user",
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
            VALUES (?, 'linq', ?, ?)
            """,
            (
                user_id,
                role,
                content,
            ),
        )

        conn.commit()

        return cursor.lastrowid

    finally:

        conn.close()


def memory_data(**changes):

    payload = {
        "category": "training",
        "memory_key": "preferred_training_time",
        "content": "Prefers training in the morning",
        "evidence_type": "user_reported",
    }

    payload.update(changes)

    return payload


def create_memory(
    environment,
    operation_key="create-memory",
    **changes,
):

    user_id = environment["user_id"]

    message_id = create_message(user_id)

    result = memory_operations.remember(
        user_id,
        message_id,
        operation_key,
        memory_data(**changes),
    )

    return result["memory"]


def test_create_confirmed_memory(environment):

    memory = create_memory(environment)

    assert memory["status"] == "active"

    assert memory["evidence_type"] == "user_reported"

    assert memory["source_message_id"] is not None

    assert memory["confidence"] is None


def test_create_inferred_memory(environment):

    memory = create_memory(
        environment,
        evidence_type="inferred",
        confidence=0.7,
    )

    assert memory["evidence_type"] == "inferred"

    assert memory["confidence"] == 0.7


def test_inferred_memory_requires_confidence(environment):

    user_id = environment["user_id"]

    message_id = create_message(user_id)

    with pytest.raises(ValidationError):

        memory_operations.remember(
            user_id,
            message_id,
            "missing-confidence",
            memory_data(
                evidence_type="inferred",
            ),
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"category": "invalid"},
        {"memory_key": "invalid key"},
        {"content": "   "},
        {"confidence": 1.5},
        {"confidence": -0.1},
        {"evidence_type": "invented"},
    ],
)
def test_invalid_memory_rejected(
    environment,
    changes,
):

    user_id = environment["user_id"]

    message_id = create_message(user_id)

    with pytest.raises(ValidationError):

        memory_operations.remember(
            user_id,
            message_id,
            "invalid-memory",
            memory_data(**changes),
        )


def test_memory_creation_idempotent(environment):

    user_id = environment["user_id"]

    message_id = create_message(user_id)

    payload = memory_data()

    first = memory_operations.remember(
        user_id,
        message_id,
        "same-operation",
        payload,
    )

    second = memory_operations.remember(
        user_id,
        message_id,
        "same-operation",
        payload,
    )

    assert first["replayed"] is False

    assert second["replayed"] is True

    assert (
        first["memory"]["id"]
        == second["memory"]["id"]
    )

    result = memory_operations.query_memories(
        user_id
    )

    assert result["count"] == 1


def test_identical_memory_not_duplicated(environment):

    first = create_memory(environment)

    user_id = environment["user_id"]

    message_id = create_message(user_id)

    result = memory_operations.remember(
        user_id,
        message_id,
        "new-operation",
        memory_data(),
    )

    assert result["changed"] is False

    assert result["action"] == "unchanged"

    assert result["memory"]["id"] == first["id"]


def test_conflicting_memory_requires_revision(environment):

    create_memory(environment)

    user_id = environment["user_id"]

    message_id = create_message(user_id)

    with pytest.raises(services.ConflictError):

        memory_operations.remember(
            user_id,
            message_id,
            "conflicting-memory",
            memory_data(
                content="Prefers evening training",
            ),
        )


def test_memory_revision_preserves_history(environment):

    original = create_memory(environment)

    user_id = environment["user_id"]

    message_id = create_message(user_id)

    revised = memory_operations.revise_memory(
        user_id,
        message_id,
        "revise-memory",
        {
            **memory_data(
                content="Prefers evening training",
            ),
            "expected_memory_id": original["id"],
        },
    )

    memory = revised["memory"]

    assert revised["action"] == "revised"

    assert memory["id"] != original["id"]

    assert memory["supersedes_id"] == original["id"]

    active = memory_operations.query_memories(
        user_id
    )

    history = memory_operations.query_memories(
        user_id,
        {"status": "superseded"},
    )

    assert active["count"] == 1

    assert history["count"] == 1

    assert history["memories"][0]["id"] == original["id"]


def test_confirmed_fact_replaces_inference(environment):

    original = create_memory(
        environment,
        evidence_type="inferred",
        confidence=0.7,
    )

    user_id = environment["user_id"]

    message_id = create_message(user_id)

    result = memory_operations.revise_memory(
        user_id,
        message_id,
        "confirm-inference",
        {
            **memory_data(),
            "expected_memory_id": original["id"],
        },
    )

    assert result["memory"]["evidence_type"] == "user_reported"


def test_inference_cannot_replace_confirmed_fact(environment):

    original = create_memory(environment)

    user_id = environment["user_id"]

    message_id = create_message(user_id)

    with pytest.raises(services.ConflictError):

        memory_operations.revise_memory(
            user_id,
            message_id,
            "weaker-evidence",
            {
                **memory_data(
                    content="Probably prefers evenings",
                    evidence_type="inferred",
                    confidence=0.9,
                ),
                "expected_memory_id": original["id"],
            },
        )


def test_stale_revision_rejected(environment):

    original = create_memory(environment)

    user_id = environment["user_id"]

    message_id = create_message(user_id)

    memory_operations.revise_memory(
        user_id,
        message_id,
        "first-revision",
        {
            **memory_data(
                content="Prefers evening training",
            ),
            "expected_memory_id": original["id"],
        },
    )

    with pytest.raises(services.ConflictError):

        memory_operations.revise_memory(
            user_id,
            message_id,
            "stale-revision",
            {
                **memory_data(
                    content="Prefers afternoon training",
                ),
                "expected_memory_id": original["id"],
            },
        )


def test_revision_cannot_change_identity(environment):

    original = create_memory(environment)

    user_id = environment["user_id"]

    message_id = create_message(user_id)

    with pytest.raises(services.ConflictError):

        memory_operations.revise_memory(
            user_id,
            message_id,
            "change-identity",
            {
                **memory_data(
                    memory_key="different_memory",
                ),
                "expected_memory_id": original["id"],
            },
        )


def test_memory_retraction(environment):

    original = create_memory(environment)

    user_id = environment["user_id"]

    message_id = create_message(user_id)

    result = memory_operations.retract_memory(
        user_id,
        message_id,
        "retract-memory",
        {
            "memory_id": original["id"],
        },
    )

    assert result["memory"]["status"] == "retracted"

    assert result["action"] == "retracted"

    assert memory_operations.query_memories(
        user_id
    )["count"] == 0

    history = memory_operations.query_memories(
        user_id,
        {"status": "retracted"},
    )

    assert history["count"] == 1


def test_retracted_memory_not_automatically_recreated(
    environment,
):

    original = create_memory(environment)

    user_id = environment["user_id"]

    message_id = create_message(user_id)

    memory_operations.retract_memory(
        user_id,
        message_id,
        "retract",
        {"memory_id": original["id"]},
    )

    with pytest.raises(services.ConflictError):

        memory_operations.remember(
            user_id,
            create_message(user_id),
            "automatic-recreation",
            memory_data(),
        )


def test_explicit_memory_restoration(environment):

    original = create_memory(environment)

    user_id = environment["user_id"]

    memory_operations.retract_memory(
        user_id,
        create_message(user_id),
        "retract",
        {"memory_id": original["id"]},
    )

    result = memory_operations.revise_memory(
        user_id,
        create_message(user_id),
        "restore",
        {
            **memory_data(),
            "expected_memory_id": original["id"],
        },
    )

    assert result["action"] == "restored"

    assert result["memory"]["status"] == "active"

    assert result["memory"]["supersedes_id"] == original["id"]


def test_inference_cannot_restore_retracted_memory(
    environment,
):

    original = create_memory(environment)

    user_id = environment["user_id"]

    memory_operations.retract_memory(
        user_id,
        create_message(user_id),
        "retract",
        {"memory_id": original["id"]},
    )

    with pytest.raises(services.ConflictError):

        memory_operations.revise_memory(
            user_id,
            create_message(user_id),
            "inferred-restoration",
            {
                **memory_data(
                    evidence_type="inferred",
                    confidence=0.9,
                ),
                "expected_memory_id": original["id"],
            },
        )


def test_cross_user_memory_query(environment):

    create_memory(environment)

    result = memory_operations.query_memories(
        environment["other_user_id"]
    )

    assert result["count"] == 0


def test_cross_user_revision_rejected(environment):

    original = create_memory(environment)

    other_user_id = environment["other_user_id"]

    with pytest.raises(services.NotFoundError):

        memory_operations.revise_memory(
            other_user_id,
            create_message(other_user_id),
            "cross-user-revision",
            {
                **memory_data(),
                "expected_memory_id": original["id"],
            },
        )


def test_cross_user_retraction_rejected(environment):

    original = create_memory(environment)

    other_user_id = environment["other_user_id"]

    with pytest.raises(services.NotFoundError):

        memory_operations.retract_memory(
            other_user_id,
            create_message(other_user_id),
            "cross-user-retraction",
            {"memory_id": original["id"]},
        )


def test_cross_user_source_message_rejected(environment):

    user_id = environment["user_id"]

    other_user_id = environment["other_user_id"]

    with pytest.raises(services.NotFoundError):

        memory_operations.remember(
            user_id,
            create_message(other_user_id),
            "invalid-source",
            memory_data(),
        )


def test_assistant_message_cannot_be_source(environment):

    user_id = environment["user_id"]

    message_id = create_message(
        user_id,
        role="assistant",
    )

    with pytest.raises(services.NotFoundError):

        memory_operations.remember(
            user_id,
            message_id,
            "assistant-source",
            memory_data(),
        )


def test_nonexistent_source_rejected(environment):

    with pytest.raises(services.NotFoundError):

        memory_operations.remember(
            environment["user_id"],
            999999,
            "nonexistent-source",
            memory_data(),
        )


def test_query_by_category(environment):

    create_memory(environment)

    create_memory(
        environment,
        operation_key="nutrition-memory",
        category="nutrition",
        memory_key="preferred_breakfast",
        content="Prefers oats for breakfast",
    )

    result = memory_operations.query_memories(
        environment["user_id"],
        {"category": "nutrition"},
    )

    assert result["count"] == 1

    assert result["memories"][0]["category"] == "nutrition"


def test_memory_search(environment):

    create_memory(environment)

    result = memory_operations.query_memories(
        environment["user_id"],
        {"search": "morning"},
    )

    assert result["count"] == 1


def test_search_wildcards_are_literal(environment):

    create_memory(environment)

    result = memory_operations.query_memories(
        environment["user_id"],
        {"search": "%"},
    )

    assert result["count"] == 0


def test_memory_pagination(environment):

    for index in range(3):

        create_memory(
            environment,
            operation_key=f"memory-{index}",
            memory_key=f"preference_{index}",
        )

    first = memory_operations.query_memories(
        environment["user_id"],
        {"limit": 2},
    )

    second = memory_operations.query_memories(
        environment["user_id"],
        {
            "limit": 2,
            "offset": 2,
        },
    )

    assert first["count"] == 2

    assert first["has_more"] is True

    assert second["count"] == 1

    assert second["has_more"] is False

    first_ids = {
        memory["id"]
        for memory in first["memories"]
    }

    second_ids = {
        memory["id"]
        for memory in second["memories"]
    }

    assert first_ids.isdisjoint(second_ids)


def test_memory_persists_after_database_reinitialisation(
    environment,
):

    original = create_memory(environment)

    database.init_db()

    result = memory_operations.query_memories(
        environment["user_id"]
    )

    assert result["count"] == 1

    assert result["memories"][0]["id"] == original["id"]