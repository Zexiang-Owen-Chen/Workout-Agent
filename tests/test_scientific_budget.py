import sqlite3

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import scientific_budget as budget
import agent_science_tools as tools
import proactive_science as proactive


@pytest.fixture
def isolated_database(
    tmp_path,
    monkeypatch,
):

    path = tmp_path / "science_test.db"

    def connect():

        conn = sqlite3.connect(
            path,
            timeout=10,
        )

        conn.execute(
            "PRAGMA foreign_keys = ON"
        )

        conn.row_factory = sqlite3.Row

        return conn

    monkeypatch.setattr(
        budget.database,
        "get_connection",
        connect,
    )

    conn = connect()

    try:

        conn.executescript("""
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                role TEXT NOT NULL
            );

            INSERT INTO messages
                (id, user_id, role)
            VALUES
                (1, 1, 'user'),
                (2, 1, 'user'),
                (3, 2, 'user'),
                (4, 1, 'assistant');
        """)

        conn.commit()

    finally:

        conn.close()

    return connect


def test_first_search(isolated_database):

    result = budget.reserve_search(
        1,
        1,
        "call-1",
    )

    assert result["allowed"] is True

    assert result["remaining"] == 1


def test_hard_search_limit(isolated_database):

    assert budget.reserve_search(
        1, 1, "a"
    )["allowed"]

    assert budget.reserve_search(
        1, 1, "b"
    )["allowed"]

    result = budget.reserve_search(
        1, 1, "c"
    )

    assert result["allowed"] is False

    assert result["reason"] == (
        "search_budget_exhausted"
    )


def test_duplicate_attempt_blocked(
    isolated_database,
):

    budget.reserve_search(
        1, 1, "same-call"
    )

    result = budget.reserve_search(
        1, 1, "same-call"
    )

    assert result["allowed"] is False

    assert result["remaining"] == 1

    assert result["reason"] == (
        "previous_attempt_reserved"
    )


def test_message_budget_isolation(
    isolated_database,
):

    budget.reserve_search(
        1, 1, "a"
    )

    budget.reserve_search(
        1, 1, "b"
    )

    assert budget.reserve_search(
        1, 2, "a"
    )["allowed"]


def test_user_budget_isolation(
    isolated_database,
):

    budget.reserve_search(
        1, 1, "a"
    )

    budget.reserve_search(
        1, 1, "b"
    )

    assert budget.reserve_search(
        2, 3, "a"
    )["allowed"]


@pytest.mark.parametrize(
    "user_id,message_id",
    [
        (2, 1),
        (1, 3),
        (1, 4),
        (1, 999),
    ],
)
def test_invalid_ownership(
    isolated_database,
    user_id,
    message_id,
):

    with pytest.raises(RuntimeError):

        budget.reserve_search(
            user_id,
            message_id,
            "a",
        )


@pytest.mark.parametrize(
    "call_id",
    [
        None,
        "",
        " ",
        "x" * 256,
    ],
)
def test_invalid_call_identifier(
    isolated_database,
    call_id,
):

    with pytest.raises(ValueError):

        budget.reserve_search(
            1,
            1,
            call_id,
        )


def test_concurrent_budget_reservation(
    isolated_database,
):

    def attempt(index):

        return budget.reserve_search(
            1,
            1,
            f"call-{index}",
        )

    with ThreadPoolExecutor(
        max_workers=8
    ) as executor:

        results = list(
            executor.map(
                attempt,
                range(20),
            )
        )

    assert sum(
        result["allowed"]
        for result in results
    ) == 2


def test_concurrent_duplicate_reservation(
    isolated_database,
):

    def attempt(index):

        return budget.reserve_search(
            1,
            1,
            "same-call",
        )

    with ThreadPoolExecutor(
        max_workers=8
    ) as executor:

        results = list(
            executor.map(
                attempt,
                range(20),
            )
        )

    assert sum(
        result["allowed"]
        for result in results
    ) == 1


def test_budget_persists_across_connections(
    isolated_database,
):

    budget.reserve_search(
        1, 1, "a"
    )

    budget.reserve_search(
        1, 1, "b"
    )

    conn = isolated_database()

    try:

        count = conn.execute(
            """
            SELECT COUNT(*)
            FROM scientific_search_attempts
            WHERE message_id = 1
            """
        ).fetchone()[0]

        assert count == 2

    finally:

        conn.close()

    assert not budget.reserve_search(
        1, 1, "c"
    )["allowed"]


def test_budget_cascade_deletion(
    isolated_database,
):

    budget.reserve_search(
        1, 1, "a"
    )

    conn = isolated_database()

    try:

        conn.execute(
            "DELETE FROM messages WHERE id = 1"
        )

        conn.commit()

        assert conn.execute(
            """
            SELECT COUNT(*)
            FROM scientific_search_attempts
            """
        ).fetchone()[0] == 0

    finally:

        conn.close()


def test_agent_search_hard_limit(
    isolated_database,
    monkeypatch,
):

    calls = []

    monkeypatch.setattr(
        tools,
        "verify_context",
        lambda context: None,
    )

    def mock_search(**kwargs):

        calls.append(kwargs)

        return {
            "status": "success",
            "results": [],
            "count": 0,
        }

    monkeypatch.setattr(
        tools,
        "search_scientific_evidence",
        mock_search,
    )

    arguments = tools.ScientificSearchArguments(
        query="resistance training"
    )

    for index in range(5):

        context = SimpleNamespace(
            user_id=1,
            message_id=1,
            tool_call_id=f"call-{index}",
        )

        result = tools.search_science(
            context,
            arguments,
        )

        if index < 2:

            assert result["status"] == "success"

        else:

            assert result["status"] == (
                "search_not_permitted"
            )

    assert len(calls) == 2


def test_failed_search_consumes_budget(
    isolated_database,
    monkeypatch,
):

    monkeypatch.setattr(
        tools,
        "verify_context",
        lambda context: None,
    )

    calls = []

    def failed_search(**kwargs):

        calls.append(kwargs)

        return {
            "status": "unavailable",
            "results": [],
            "count": 0,
        }

    monkeypatch.setattr(
        tools,
        "search_scientific_evidence",
        failed_search,
    )

    arguments = tools.ScientificSearchArguments(
        query="muscle hypertrophy"
    )

    for index in range(3):

        result = tools.search_science(
            SimpleNamespace(
                user_id=1,
                message_id=1,
                tool_call_id=str(index),
            ),
            arguments,
        )

    assert len(calls) == 2

    assert result["status"] == (
        "search_not_permitted"
    )


def test_invalid_query_not_transmitted(
    isolated_database,
    monkeypatch,
):

    monkeypatch.setattr(
        tools,
        "verify_context",
        lambda context: None,
    )

    def unexpected_search(**kwargs):

        pytest.fail(
            "Private identifier transmitted"
        )

    monkeypatch.setattr(
        tools,
        "search_scientific_evidence",
        unexpected_search,
    )

    arguments = tools.ScientificSearchArguments(
        query="john@example.com"
    )

    with pytest.raises(ValueError):

        tools.search_science(
            SimpleNamespace(
                user_id=1,
                message_id=1,
                tool_call_id="a",
            ),
            arguments,
        )


def test_proactive_science_success(
    monkeypatch,
):

    def mock_search(**kwargs):

        assert kwargs["limit"] == 3

        return {
            "status": "success",

            "provider": "PubMed",

            "results": [
                {
                    "title": "Training review",
                    "pmid": "12345678",
                    "abstract": "Example abstract",
                    "full_text_read": False,
                }
            ],
        }

    monkeypatch.setattr(
        proactive,
        "search_scientific_evidence",
        mock_search,
    )

    result = proactive.execute_proactive_search(
        '{"query":"resistance training"}'
    )

    assert result["status"] == "success"

    assert result["count"] == 1

    assert result["results"][0][
        "full_text_read"
    ] is False


@pytest.mark.parametrize(
    "arguments",
    [
        "{}",
        "invalid json",
        '{"query":"john@example.com"}',
        '{"query":"training","user_id":1}',
        '{"query":"training","limit":100}',
    ],
)
def test_invalid_proactive_search(
    monkeypatch,
    arguments,
):

    def unexpected_search(**kwargs):

        pytest.fail(
            "Invalid proactive request transmitted"
        )

    monkeypatch.setattr(
        proactive,
        "search_scientific_evidence",
        unexpected_search,
    )

    result = proactive.execute_proactive_search(
        arguments
    )

    assert result["status"] == (
        "invalid_search_request"
    )


def test_proactive_provider_failure(
    monkeypatch,
):

    monkeypatch.setattr(
        proactive,
        "search_scientific_evidence",

        lambda **kwargs: {
            "status": "unavailable",
            "results": [],
        },
    )

    result = proactive.execute_proactive_search(
        '{"query":"training recovery"}'
    )

    assert result["status"] == "unavailable"

    assert result["count"] == 0


def test_proactive_evidence_size_limit(
    monkeypatch,
):

    monkeypatch.setattr(
        proactive,
        "search_scientific_evidence",

        lambda **kwargs: {
            "status": "success",

            "results": [
                {
                    "title": "Oversized evidence",
                    "abstract": "x" * 100000,
                }
            ],
        },
    )

    result = proactive.execute_proactive_search(
        '{"query":"training recovery"}'
    )

    assert result["count"] == 0