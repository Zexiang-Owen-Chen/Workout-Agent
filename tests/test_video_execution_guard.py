from types import SimpleNamespace

import ai_agent as agent


def state(status="awaiting_intent", exercise=None):
    return {
        "id": 1,
        "status": status,
        "exercise_name": exercise,
        "expires_at": "2099-01-01T00:00:00Z",
    }


def test_unqueued_video_never_confirmed():
    reply = agent.verified_video_reply([state()])
    assert "analysis has not started" in reply
    assert "queued" not in reply


def test_pending_video_confirmation():
    reply = agent.verified_video_reply(
        [state("pending", "squat")]
    )
    assert "queued" in reply
    assert "automatically" in reply


def test_processing_video_confirmation():
    reply = agent.verified_video_reply(
        [state("processing", "pushup")]
    )
    assert "pushup" in reply
    assert "processing" in reply


def test_completed_video_confirmation():
    reply = agent.verified_video_reply(
        [state("completed", "squat")]
    )
    assert "completed" in reply


def test_failed_video_never_confirmed():
    reply = agent.verified_video_reply(
        [state("failed", "squat")]
    )
    assert "could not be completed" in reply
    assert "queued" not in reply


def test_expired_video():
    reply = agent.verified_video_reply([state("expired")])
    assert "expired" in reply
    assert "send it again" in reply


def test_cancelled_video():
    reply = agent.verified_video_reply([state("cancelled")])
    assert "cancelled" in reply


def test_multiple_video_states():
    reply = agent.verified_video_reply([
        state("pending", "squat"),
        state("awaiting_intent"),
    ])
    assert "queued" in reply
    assert "analysis has not started" in reply


def test_video_disabled(monkeypatch):
    monkeypatch.setenv("WORKOUT_VIDEO_ENABLED", "false")
    assert agent.current_video_states(None) == []


def test_video_state_isolation(monkeypatch):
    import sqlite3

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row

    conn.execute("""
        CREATE TABLE video_attachments (
            id INTEGER,
            user_id INTEGER,
            message_id INTEGER,
            attachment_index INTEGER,
            status TEXT,
            exercise_name TEXT,
            expires_at TEXT
        )
    """)

    conn.executemany(
        "INSERT INTO video_attachments VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (1, 1, 10, 0, "pending", "squat", "2099"),
            (2, 2, 10, 0, "pending", "pushup", "2099"),
            (3, 1, 11, 0, "pending", "pushup", "2099"),
        ],
    )

    monkeypatch.setenv("WORKOUT_VIDEO_ENABLED", "true")
    monkeypatch.setattr(
        agent.database, "get_connection", lambda: conn
    )

    rows = agent.current_video_states(
        SimpleNamespace(user_id=1, message_id=10)
    )

    assert len(rows) == 1
    assert rows[0]["id"] == 1


def test_missing_tool_call_triggers_review(monkeypatch):
    requests = []
    saved = []

    monkeypatch.setattr(
        agent, "build_messages", lambda history: []
    )
    monkeypatch.setattr(
        agent, "add_runtime_context", lambda *args: None
    )
    monkeypatch.setattr(
        agent, "add_memory_context", lambda *args: None
    )
    monkeypatch.setattr(
        agent, "load_or_create_execution",
        lambda **kwargs: {
            "final_reply": None,
            "transcript": [],
            "revision": 0,
        },
    )
    monkeypatch.setattr(
        agent, "current_video_states",
        lambda context: [state()],
    )

    def request(messages, enable_tools):
        requests.append(messages)
        return SimpleNamespace(
            content="Your squat video is queued.",
            tool_calls=[],
        )

    def save(**kwargs):
        saved.append(kwargs)
        return 1

    monkeypatch.setattr(agent, "request_model", request)
    monkeypatch.setattr(agent, "save_execution", save)

    reply = agent.generate_durable_reply(
        [],
        SimpleNamespace(user_id=1, message_id=10),
    )

    assert len(requests) == 2
    assert "analysis has not started" in reply
    assert "queued" not in reply
    assert saved[-1]["final_reply"] == reply
