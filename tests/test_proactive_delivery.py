from concurrent.futures import ThreadPoolExecutor

from datetime import datetime, timedelta, timezone

from threading import Barrier

from uuid import uuid4

import pytest

import database
import services

import proactive_delivery as delivery
import proactive_policy as policy
import preference_operations as preferences
import message_handler
import proactive_worker


NOW = datetime(
    2026, 12, 17, 12, 0,
    tzinfo=timezone.utc,
)


def execute(sql, arguments=()):

    conn = database.get_connection()

    try:

        cursor = conn.execute(
            sql,
            arguments,
        )

        result = cursor.lastrowid

        conn.commit()

        return result

    finally:

        conn.close()


def fetch(sql, arguments=()):

    conn = database.get_connection()

    try:

        return [
            dict(row)

            for row in conn.execute(
                sql,
                arguments,
            ).fetchall()
        ]

    finally:

        conn.close()


def add_user_message(
    user_id,
    now=NOW,
    status="completed",
    content="My training is going well.",
):

    return execute(
        """
        INSERT INTO messages (
            user_id,
            channel,
            role,
            content,
            external_id,
            created_at,
            processing_status
        )

        VALUES (
            ?,
            'linq',
            'user',
            ?,
            ?,
            ?,
            ?
        )
        """,
        (
            user_id,
            content,
            "linq:" + uuid4().hex,
            policy.format_utc(now),
            status,
        ),
    )


def add_contact(
    user_id,
    now,
    status="completed",
    error=None,
):

    return execute(
        """
        INSERT INTO messages (
            user_id,
            channel,
            role,
            content,
            external_id,
            created_at,
            processed_at,
            processing_status,
            last_error
        )

        VALUES (
            ?,
            'linq',
            'assistant',
            'Checking in',
            ?,
            ?,
            ?,
            ?,
            ?
        )
        """,
        (
            user_id,
            "linq:proactive:" + uuid4().hex,
            policy.format_utc(now),
            policy.format_utc(now),
            status,
            error,
        ),
    )


def set_preferences(
    user_id,
    enabled=True,
    nutrition=False,
    preferred_time=None,
):

    execute(
        """
        INSERT INTO user_agent_preferences (
            user_id,
            proactive_enabled,
            nutrition_reminders_enabled,
            preferred_contact_time
        )

        VALUES (?, ?, ?, ?)

        ON CONFLICT(user_id)
        DO UPDATE SET
            proactive_enabled =
                excluded.proactive_enabled,

            nutrition_reminders_enabled =
                excluded.nutrition_reminders_enabled,

            preferred_contact_time =
                excluded.preferred_contact_time
        """,
        (
            user_id,
            int(enabled),
            int(nutrition),
            preferred_time,
        ),
    )


def get_message(message_id):

    return fetch(
        """
        SELECT *
        FROM messages
        WHERE id = ?
        """,
        (message_id,),
    )[0]


def decision(category="training"):

    return {
        "decision": {
            "should_contact": True,
            "category": category,
            "reason": "Meaningful progress",
            "message": "Great progress this week!",
        }
    }


def queue(user_id, category="training"):

    claim = delivery.claim_evaluation(
        user_id,
        NOW,
    )

    assert claim is not None

    message_id = delivery.queue_contact(
        claim,
        decision(category),
        NOW,
    )

    assert message_id is not None

    return message_id


@pytest.fixture
def env(tmp_path, monkeypatch):

    monkeypatch.setattr(
        database,
        "DB_NAME",
        str(tmp_path / "proactive.db"),
    )

    database.init_db()

    a = services.register_user({
        "name": "User A",
        "phone": "+447700900001",
    })["id"]

    b = services.register_user({
        "name": "User B",
        "phone": "+447700900002",
    })["id"]

    source_a = add_user_message(
        a,
        NOW - timedelta(hours=2),
    )

    source_b = add_user_message(
        b,
        NOW - timedelta(hours=2),
    )

    def unexpected_send(*args, **kwargs):

        pytest.fail(
            "Unexpected external API request"
        )

    monkeypatch.setattr(
        delivery,
        "send_message",
        unexpected_send,
    )

    return {
        "a": a,
        "b": b,
        "source_a": source_a,
        "source_b": source_b,
    }


# ============================================================
# Preferences and explicit permission
# ============================================================

def test_default_disabled(env):

    result = preferences.get_preferences(
        env["a"]
    )

    assert result["proactive_enabled"] is False

    assert result[
        "nutrition_reminders_enabled"
    ] is False

    assert delivery.claim_evaluation(
        env["a"],
        NOW,
    ) is None


def test_enable_preferences(env):

    result = preferences.update_preferences(
        env["a"],
        env["source_a"],
        "enable-a",
        {"proactive_enabled": True},
    )

    assert result["changed"]

    assert result["preferences"][
        "proactive_enabled"
    ] is True

    assert preferences.get_preferences(
        env["b"]
    )["proactive_enabled"] is False


def test_preference_retry(env):

    arguments = (
        env["a"],
        env["source_a"],
        "enable-a",
        {"proactive_enabled": True},
    )

    first = preferences.update_preferences(
        *arguments
    )

    second = preferences.update_preferences(
        *arguments
    )

    assert first["replayed"] is False

    assert second["replayed"] is True


def test_cross_user_source_rejected(env):

    with pytest.raises(
        services.ServiceError
    ):

        preferences.update_preferences(
            env["a"],
            env["source_b"],
            "invalid-source",
            {"proactive_enabled": True},
        )

    assert not preferences.get_preferences(
        env["a"]
    )["proactive_enabled"]


def test_nutrition_requires_separate_consent(env):

    set_preferences(env["a"])

    result = policy.check_contact_permission(
        env["a"],
        NOW,
        "nutrition",
    )

    assert not result["allowed"]

    assert (
        "nutrition_reminders_disabled"
        in result["blocking_reasons"]
    )


def test_nutrition_consent_without_global_consent(env):

    set_preferences(
        env["a"],
        enabled=False,
        nutrition=True,
    )

    assert not policy.check_contact_permission(
        env["a"],
        NOW,
        "nutrition",
    )["allowed"]


# ============================================================
# Time and frequency boundaries
# ============================================================

@pytest.mark.parametrize(
    "hour,minute,allowed",
    [
        (7, 59, False),
        (8, 0, True),
        (12, 0, True),
        (21, 59, True),
        (22, 0, False),
        (23, 59, False),
    ],
)
def test_quiet_hours(
    env,
    hour,
    minute,
    allowed,
):

    set_preferences(env["a"])

    now = NOW.replace(
        hour=hour,
        minute=minute,
    )

    assert policy.check_contact_permission(
        env["a"],
        now,
    )["allowed"] is allowed


def test_timezone_respected(env):

    set_preferences(env["a"])

    execute(
        """
        UPDATE users
        SET timezone = 'Asia/Shanghai'
        WHERE id = ?
        """,
        (env["a"],),
    )

    result = policy.check_contact_permission(
        env["a"],
        NOW.replace(hour=15),
    )

    assert not result["allowed"]

    assert (
        "quiet_hours"
        in result["blocking_reasons"]
    )


def test_preferred_time(env):

    set_preferences(
        env["a"],
        preferred_time="15:00",
    )

    assert not policy.check_contact_permission(
        env["a"],
        NOW,
    )["allowed"]

    assert policy.check_contact_permission(
        env["a"],
        NOW.replace(hour=14),
    )["allowed"]


@pytest.mark.parametrize(
    "elapsed,allowed",
    [
        (timedelta(hours=23, minutes=59), False),
        (timedelta(hours=24), True),
        (timedelta(hours=25), True),
    ],
)
def test_minimum_contact_interval(
    env,
    elapsed,
    allowed,
):

    set_preferences(env["a"])

    add_contact(
        env["a"],
        NOW - elapsed,
    )

    assert policy.check_contact_permission(
        env["a"],
        NOW,
    )["allowed"] is allowed


def test_weekly_limit(env):

    user_id = env["a"]

    set_preferences(user_id)

    for days in (6, 4, 2):

        add_contact(
            user_id,
            NOW - timedelta(days=days),
        )

        add_user_message(
            user_id,
            NOW - timedelta(
                days=days,
                hours=-1,
            ),
        )

    result = policy.check_contact_permission(
        user_id,
        NOW,
    )

    assert not result["allowed"]

    assert (
        "weekly_contact_limit"
        in result["blocking_reasons"]
    )


def test_unanswered_contacts_pause(env):

    user_id = env["a"]

    set_preferences(user_id)

    add_contact(
        user_id,
        NOW - timedelta(days=4),
    )

    add_contact(
        user_id,
        NOW - timedelta(days=2),
    )

    result = policy.check_contact_permission(
        user_id,
        NOW,
    )

    assert not result["allowed"]

    assert (
        "unanswered_contact_limit"
        in result["blocking_reasons"]
    )

    add_user_message(user_id, NOW)

    assert policy.check_contact_permission(
        user_id,
        NOW,
    )["allowed"]


def test_uncertain_delivery_counts(env):

    user_id = env["a"]

    set_preferences(user_id)

    add_contact(
        user_id,
        NOW - timedelta(hours=2),
        status="failed",
        error=(
            "proactive:DeliveryUncertain:"
            "ReadTimeout"
        ),
    )

    result = policy.check_contact_permission(
        user_id,
        NOW,
    )

    assert not result["allowed"]

    assert result["history"][
        "weekly_contact_count"
    ] == 1


def test_cancelled_message_does_not_count(env):

    user_id = env["a"]

    set_preferences(user_id)

    add_contact(
        user_id,
        NOW - timedelta(hours=1),
        status="failed",
        error="proactive:PermissionChanged",
    )

    assert policy.check_contact_permission(
        user_id,
        NOW,
    )["allowed"]


# ============================================================
# Scheduling and concurrency
# ============================================================

def test_evaluation_claim_is_exclusive(env):

    user_id = env["a"]

    set_preferences(user_id)

    barrier = Barrier(2)

    def claim():

        barrier.wait(timeout=5)

        return delivery.claim_evaluation(
            user_id,
            NOW,
        )

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        futures = [
            executor.submit(claim)
            for _ in range(2)
        ]

        results = [
            future.result(timeout=15)
            for future in futures
        ]

    assert sum(
        result is not None
        for result in results
    ) == 1


def test_blocked_user_does_not_starve_others(env):

    a = env["a"]
    b = env["b"]

    set_preferences(
        a,
        preferred_time="20:00",
    )

    set_preferences(b)

    assert delivery.get_candidate_users(
        limit=1,
        now=NOW,
    ) == [a]

    assert delivery.claim_evaluation(
        a,
        NOW,
    ) is None

    assert delivery.get_candidate_users(
        limit=1,
        now=NOW,
    ) == [b]


def test_queue_cannot_be_replayed(env):

    user_id = env["a"]

    set_preferences(user_id)

    claim = delivery.claim_evaluation(
        user_id,
        NOW,
    )

    first = delivery.queue_contact(
        claim,
        decision(),
        NOW,
    )

    second = delivery.queue_contact(
        claim,
        decision(),
        NOW,
    )

    assert first is not None

    assert second is None

    assert len(fetch(
        "SELECT * FROM proactive_deliveries"
    )) == 1


def test_expired_evaluation_rejected(env):

    user_id = env["a"]

    set_preferences(user_id)

    claim = delivery.claim_evaluation(
        user_id,
        NOW,
    )

    assert delivery.queue_contact(
        claim,
        decision(),
        NOW + timedelta(hours=7),
    ) is None


def test_new_message_invalidates_queue(env):

    user_id = env["a"]

    set_preferences(user_id)

    claim = delivery.claim_evaluation(
        user_id,
        NOW,
    )

    add_user_message(user_id)

    assert delivery.queue_contact(
        claim,
        decision(),
        NOW,
    ) is None


def test_revoked_permission_invalidates_queue(env):

    user_id = env["a"]

    set_preferences(user_id)

    claim = delivery.claim_evaluation(
        user_id,
        NOW,
    )

    set_preferences(
        user_id,
        enabled=False,
    )

    assert delivery.queue_contact(
        claim,
        decision(),
        NOW,
    ) is None


# ============================================================
# Delivery and external API failure
# ============================================================

def test_successful_delivery(env, monkeypatch):

    user_id = env["a"]

    set_preferences(user_id)

    message_id = queue(user_id)

    task = delivery.claim_next_contact(NOW)

    assert task["id"] == message_id

    calls = []

    def send(**kwargs):

        calls.append(kwargs)

        return {"accepted": True}

    monkeypatch.setattr(
        delivery,
        "send_message",
        send,
    )

    monkeypatch.setattr(
        delivery,
        "normalise_now",
        lambda now=None: NOW,
    )

    assert delivery.deliver_contact(
        task
    ) == "accepted"

    assert len(calls) == 1

    assert calls[0]["recipient"] == (
        "+447700900001"
    )

    assert calls[0]["text"] == (
        "Great progress this week!"
    )

    assert len(
        calls[0]["idempotency_key"]
    ) == 64

    assert get_message(message_id)[
        "processing_status"
    ] == "completed"

    assert delivery.claim_next_contact(
        NOW
    ) is None


def test_delivery_claim_is_exclusive(env):

    user_id = env["a"]

    set_preferences(user_id)

    queue(user_id)

    barrier = Barrier(2)

    def claim():

        barrier.wait(timeout=5)

        return delivery.claim_next_contact(
            NOW
        )

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        futures = [
            executor.submit(claim)
            for _ in range(2)
        ]

        results = [
            future.result(timeout=15)
            for future in futures
        ]

    assert sum(
        result is not None
        for result in results
    ) == 1


def test_revoked_permission_before_claim(env):

    user_id = env["a"]

    set_preferences(user_id)

    message_id = queue(user_id)

    set_preferences(
        user_id,
        enabled=False,
    )

    assert delivery.claim_next_contact(
        NOW
    ) is None

    assert get_message(message_id)[
        "processing_status"
    ] == "failed"


def test_revoked_permission_after_claim(
    env,
    monkeypatch,
):

    user_id = env["a"]

    set_preferences(user_id)

    message_id = queue(user_id)

    task = delivery.claim_next_contact(NOW)

    set_preferences(
        user_id,
        enabled=False,
    )

    monkeypatch.setattr(
        delivery,
        "normalise_now",
        lambda now=None: NOW,
    )

    assert delivery.deliver_contact(
        task
    ) == "cancelled"

    assert get_message(message_id)[
        "processing_status"
    ] == "failed"


def test_recipient_change_cancels_delivery(env):

    user_id = env["a"]

    set_preferences(user_id)

    message_id = queue(user_id)

    execute(
        """
        UPDATE users
        SET phone = '+447700900003'
        WHERE id = ?
        """,
        (user_id,),
    )

    assert delivery.claim_next_contact(
        NOW
    ) is None

    assert get_message(message_id)[
        "last_error"
    ] == "proactive:RecipientChanged"


def test_expired_message_not_sent(env):

    user_id = env["a"]

    set_preferences(user_id)

    message_id = queue(user_id)

    assert delivery.claim_next_contact(
        NOW + timedelta(minutes=31)
    ) is None

    assert get_message(message_id)[
        "last_error"
    ] == "proactive:Expired"


def test_uncertain_delivery_never_retried(
    env,
    monkeypatch,
):

    user_id = env["a"]

    set_preferences(user_id)

    message_id = queue(user_id)

    task = delivery.claim_next_contact(NOW)

    calls = []

    def send(**kwargs):

        calls.append(kwargs)

        raise TimeoutError(
            "Unknown provider outcome"
        )

    monkeypatch.setattr(
        delivery,
        "send_message",
        send,
    )

    monkeypatch.setattr(
        delivery,
        "normalise_now",
        lambda now=None: NOW,
    )

    assert delivery.deliver_contact(
        task
    ) == "delivery_uncertain"

    assert len(calls) == 1

    assert get_message(message_id)[
        "processing_status"
    ] == "failed"

    assert delivery.claim_next_contact(
        NOW
    ) is None


def test_interrupted_delivery_recovery(env):

    user_id = env["a"]

    set_preferences(user_id)

    message_id = queue(user_id)

    assert delivery.claim_next_contact(
        NOW
    ) is not None

    assert delivery.recover_interrupted_contacts(
        NOW + timedelta(minutes=11)
    ) == 1

    assert get_message(message_id)[
        "last_error"
    ] == (
        "proactive:InterruptedDeliveryUncertain"
    )

    assert delivery.claim_next_contact(
        NOW + timedelta(minutes=11)
    ) is None


# ============================================================
# Normal conversation integration
# ============================================================

def test_pending_user_message_blocks_contact(env):

    user_id = env["a"]

    set_preferences(user_id)

    add_user_message(
        user_id,
        status="pending",
    )

    assert delivery.claim_evaluation(
        user_id,
        NOW,
    ) is None


def test_active_proactive_delivery_blocks_normal_claim(env):

    user_id = env["a"]

    set_preferences(user_id)

    queue(user_id)

    assert delivery.claim_next_contact(
        NOW
    ) is not None

    add_user_message(
        user_id,
        status="pending",
    )

    assert message_handler.claim_next_message() is None


def test_completed_proactive_message_in_history(env):

    user_id = env["a"]

    proactive_id = add_contact(
        user_id,
        NOW,
    )

    new_message_id = add_user_message(
        user_id,
        NOW,
        content="Thanks for checking in!",
    )

    history = message_handler.get_task_history({
        "id": new_message_id,
        "user_id": user_id,
    })

    ids = [
        message["id"]
        for message in history
    ]

    assert proactive_id in ids

    assert ids[-1] == new_message_id

    assert all(
        message["user_id"] == user_id
        for message in history
    )


def test_failed_proactive_message_not_in_history(env):

    user_id = env["a"]

    failed_id = add_contact(
        user_id,
        NOW,
        status="failed",
    )

    new_message_id = add_user_message(
        user_id,
        NOW,
    )

    history = message_handler.get_task_history({
        "id": new_message_id,
        "user_id": user_id,
    })

    assert failed_id not in {
        message["id"]
        for message in history
    }


def test_global_switch_blocks_worker(
    env,
    monkeypatch,
):

    monkeypatch.setenv(
        "WORKOUT_PROACTIVE_ENABLED",
        "false",
    )

    def unexpected():

        pytest.fail(
            "Disabled worker performed work"
        )

    monkeypatch.setattr(
        proactive_worker,
        "recover_interrupted_contacts",
        unexpected,
    )

    worker = proactive_worker.ProactiveWorker()

    worker.run_once()

def test_opted_in_email_user_can_receive_proactive_contact(env, monkeypatch):
    import message_handler

    user_id = message_handler.get_or_create_user("proactive@example.com")["id"]
    add_user_message(user_id, NOW - timedelta(hours=2))
    assert user_id not in delivery.get_candidate_users(now=NOW)
    set_preferences(user_id)
    assert user_id in delivery.get_candidate_users(now=NOW)
    message_id = queue(user_id)
    task = delivery.claim_next_contact(NOW)
    assert task["id"] == message_id
    assert task["recipient"] == "proactive@example.com"
    assert delivery.verify_before_send(task, NOW)
    calls = []
    monkeypatch.setattr(delivery, "send_message", lambda **kwargs: calls.append(kwargs))
    monkeypatch.setattr(delivery, "normalise_now", lambda now=None: NOW)
    assert delivery.deliver_contact(task) == "accepted"
    assert calls[0]["recipient"] == "proactive@example.com"
