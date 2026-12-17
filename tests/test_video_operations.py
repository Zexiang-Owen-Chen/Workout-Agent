import sqlite3

from concurrent.futures import ThreadPoolExecutor

import pytest

import database
import services
import video_operations as video


@pytest.fixture
def db(tmp_path, monkeypatch):

    path = tmp_path / "video_test.db"

    def connect():

        conn = sqlite3.connect(
            path,
            timeout=10,
        )

        conn.row_factory = sqlite3.Row

        conn.execute(
            "PRAGMA foreign_keys = ON"
        )

        return conn

    monkeypatch.setattr(
        database,
        "get_connection",
        connect,
    )

    conn = connect()

    try:

        conn.executescript("""
            CREATE TABLE users (
                id INTEGER PRIMARY KEY
            );

            CREATE TABLE messages (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL
                    REFERENCES users(id),
                role TEXT NOT NULL
            );

            CREATE TABLE exercises (
                id INTEGER PRIMARY KEY,
                name TEXT UNIQUE COLLATE NOCASE
            );

            CREATE TABLE form_analyses (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL
                    REFERENCES users(id),
                exercise_id INTEGER NOT NULL
                    REFERENCES exercises(id),
                status TEXT NOT NULL,
                rep_count INTEGER,
                overall_score REAL,
                summary TEXT
            );

            CREATE TABLE form_reps (
                id INTEGER PRIMARY KEY,
                analysis_id INTEGER NOT NULL
                    REFERENCES form_analyses(id),
                rep_number INTEGER NOT NULL,
                score REAL,
                metrics TEXT,
                issues TEXT,
                UNIQUE(analysis_id, rep_number)
            );

            INSERT INTO users(id)
            VALUES (1), (2);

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


def register(
    user_id=1,
    message_id=1,
    index=0,
):

    return video.register_video(
        user_id,
        message_id,
        index,
        "https://media.example.com/test.mp4",
        "video/mp4",
    )


@pytest.fixture
def analysis():

    return {
        "status": "done",
        "quality": "good",
        "confidence": 0.9,
        "view": "side",
        "rep_count": 1,
        "overall_score": 85,
        "summary": "One repetition detected.",
        "reps": [
            {
                "rep_number": 1,
                "score": 85,
                "metrics": {
                    "knee_angle": 90,
                },
                "issues": [],
            }
        ],
    }


def prepare_task():

    row = register()

    video.request_analysis(
        1,
        row["id"],
        "squat",
    )

    return video.claim_next_video()


def test_register_video(db):

    row = register()

    assert row["status"] == "awaiting_intent"

    assert row["analysis"] is None

    assert "media_url" not in row

    assert "claim_token" not in row


def test_duplicate_registration(db):

    first = register()

    second = register()

    assert first["id"] == second["id"]

    assert video.list_videos(1)["count"] == 1


@pytest.mark.parametrize(
    "user_id,message_id",
    [
        (2, 1),
        (1, 3),
        (1, 4),
        (1, 999),
    ],
)
def test_message_ownership(
    db,
    user_id,
    message_id,
):

    with pytest.raises(services.NotFoundError):

        register(user_id, message_id)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "http://example.com/video.mp4",
        "file:///video.mp4",
        "https://user:password@example.com/video.mp4",
        "https://example.com:8080/video.mp4",
        "https://example.com/video.mp4#fragment",
    ],
)
def test_invalid_media_url(db, url):

    with pytest.raises(services.InvalidDataError):

        video.register_video(
            1,
            1,
            0,
            url,
            "video/mp4",
        )


def test_unsupported_content_type(db):

    with pytest.raises(services.InvalidDataError):

        video.register_video(
            1,
            1,
            0,
            "https://example.com/file",
            "application/octet-stream",
        )


def test_attachment_limit(db):

    with pytest.raises(services.InvalidDataError):

        register(index=3)


def test_outstanding_video_limit(db):

    for index in range(3):

        register(index=index)

    for index in range(2):

        register(
            message_id=2,
            index=index,
        )

    with pytest.raises(services.ConflictError):

        register(
            message_id=2,
            index=2,
        )


def test_no_analysis_without_intent(db):

    register()

    assert video.claim_next_video() is None


def test_request_analysis(db):

    row = register()

    result = video.request_analysis(
        1,
        row["id"],
        "squat",
    )

    assert result["status"] == "pending"

    assert result["exercise_name"] == "squat"


def test_duplicate_analysis_request(db):

    row = register()

    for _ in range(3):

        video.request_analysis(
            1,
            row["id"],
            "squat",
        )

    assert video.list_videos(1)["count"] == 1


def test_conflicting_exercise(db):

    row = register()

    video.request_analysis(
        1,
        row["id"],
        "squat",
    )

    with pytest.raises(services.ConflictError):

        video.request_analysis(
            1,
            row["id"],
            "pushup",
        )


def test_cross_user_analysis_request(db):

    row = register()

    with pytest.raises(services.NotFoundError):

        video.request_analysis(
            2,
            row["id"],
            "squat",
        )


def test_unsupported_exercise(db):

    row = register()

    with pytest.raises(services.InvalidDataError):

        video.request_analysis(
            1,
            row["id"],
            "bench_press",
        )


def test_concurrent_claim(db):

    row = register()

    video.request_analysis(
        1,
        row["id"],
        "squat",
    )

    with ThreadPoolExecutor(
        max_workers=8
    ) as executor:

        results = list(
            executor.map(
                lambda _: video.claim_next_video(),
                range(20),
            )
        )

    claimed = [
        result
        for result in results
        if result is not None
    ]

    assert len(claimed) == 1

    assert claimed[0]["attempt_count"] == 1


def test_same_user_serialisation(db):

    for index in range(2):

        row = register(index=index)

        video.request_analysis(
            1,
            row["id"],
            "squat",
        )

    assert video.claim_next_video() is not None

    assert video.claim_next_video() is None


def test_different_users_can_be_claimed(db):

    first = register()

    second = register(2, 3)

    video.request_analysis(
        1,
        first["id"],
        "squat",
    )

    video.request_analysis(
        2,
        second["id"],
        "pushup",
    )

    assert video.claim_next_video()["user_id"] == 1

    assert video.claim_next_video()["user_id"] == 2


def test_complete_analysis(db, analysis):

    task = prepare_task()

    result = video.complete_analysis(
        task,
        analysis,
    )

    assert result["status"] == "completed"

    assert result["analysis"]["rep_count"] == 1

    conn = db()

    try:

        assert conn.execute(
            "SELECT COUNT(*) FROM form_analyses"
        ).fetchone()[0] == 1

        assert conn.execute(
            "SELECT COUNT(*) FROM form_reps"
        ).fetchone()[0] == 1

        row = conn.execute(
            "SELECT * FROM video_attachments"
        ).fetchone()

        assert row["media_url"] is None

        assert row["claim_token"] is None

    finally:

        conn.close()


def test_duplicate_completion(db, analysis):

    task = prepare_task()

    video.complete_analysis(task, analysis)

    with pytest.raises(services.ConflictError):

        video.complete_analysis(task, analysis)


def test_invalid_claim(db, analysis):

    task = prepare_task()

    task["claim_token"] = "invalid"

    with pytest.raises(services.ConflictError):

        video.complete_analysis(task, analysis)


def test_atomic_result_rollback(db, analysis):

    task = prepare_task()

    conn = db()

    try:

        conn.execute("""
            CREATE TRIGGER reject_rep
            BEFORE INSERT ON form_reps
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'Simulated storage failure'
                );
            END
        """)

        conn.commit()

    finally:

        conn.close()

    with pytest.raises(sqlite3.IntegrityError):

        video.complete_analysis(task, analysis)

    conn = db()

    try:

        assert conn.execute(
            "SELECT COUNT(*) FROM form_analyses"
        ).fetchone()[0] == 0

        assert conn.execute(
            "SELECT COUNT(*) FROM form_reps"
        ).fetchone()[0] == 0

        assert conn.execute(
            "SELECT status FROM video_attachments"
        ).fetchone()[0] == "processing"

    finally:

        conn.close()


def test_failed_analysis(db):

    task = prepare_task()

    result = video.complete_analysis(
        task,
        {
            "status": "failed",
            "summary": "Please film from the side.",
        },
    )

    assert result["status"] == "failed"

    assert result["analysis"]["rep_count"] is None


def test_cancel_video(db):

    row = register()

    result = video.cancel_video(
        1,
        row["id"],
    )

    assert result["status"] == "cancelled"

    assert video.claim_next_video() is None


def test_cancel_processing_video(db, analysis):

    task = prepare_task()

    video.cancel_video(
        1,
        task["id"],
    )

    with pytest.raises(services.ConflictError):

        video.complete_analysis(
            task,
            analysis,
        )


def test_cross_user_cancellation(db):

    row = register()

    with pytest.raises(services.NotFoundError):

        video.cancel_video(
            2,
            row["id"],
        )


def test_video_history_isolation(db):

    register()

    register(2, 3)

    assert video.list_videos(1)["count"] == 1

    assert video.list_videos(2)["count"] == 1


def test_expired_video(db):

    row = register()

    conn = db()

    try:

        conn.execute(
            """
            UPDATE video_attachments
            SET expires_at = '2000-01-01T00:00:00Z'
            """
        )

        conn.commit()

    finally:

        conn.close()

    assert video.expire_videos() == 1

    assert video.list_videos(1)["videos"][0][
        "status"
    ] == "expired"

    with pytest.raises(services.ConflictError):

        video.request_analysis(
            1,
            row["id"],
            "squat",
        )


def mark_interrupted(db):

    conn = db()

    try:

        conn.execute(
            """
            UPDATE video_attachments
            SET processing_started_at =
                '2000-01-01T00:00:00Z'
            """
        )

        conn.commit()

    finally:

        conn.close()


def test_recover_interrupted_video(db):

    first = prepare_task()

    mark_interrupted(db)

    assert video.recover_interrupted_videos() == 1

    second = video.claim_next_video()

    assert first["id"] == second["id"]

    assert first["claim_token"] != second["claim_token"]

    assert second["attempt_count"] == 2


def test_recovery_excludes_active_video(db):

    task = prepare_task()

    mark_interrupted(db)

    assert video.recover_interrupted_videos(
        active_video_ids={task["id"]}
    ) == 0


def test_retry_limit(db):

    prepare_task()

    mark_interrupted(db)

    video.recover_interrupted_videos()

    video.claim_next_video()

    mark_interrupted(db)

    video.recover_interrupted_videos()

    assert video.claim_next_video() is None

    assert video.list_videos(1)["videos"][0][
        "status"
    ] == "failed"