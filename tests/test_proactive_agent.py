import pytest

from pydantic import ValidationError

import proactive_agent


def permission(
    allowed=True,
    message_id=10,
):

    return {
        "allowed": allowed,

        "blocking_reasons": (
            []
            if allowed
            else ["proactive_disabled"]
        ),

        "local_time":
            "2026-12-17T12:00:00+00:00",

        "history": {
            "latest_user_message_id": message_id,
        },
    }


def decision(
    should_contact=True,
    category="training",
):

    return proactive_agent.ProactiveDecision(
        should_contact=should_contact,

        category=category,

        reason="Meaningful progress",

        message=(
            "Great progress with your training!"
            if should_contact
            else None
        ),
    )


def test_valid_contact_decision():

    result = decision()

    assert result.should_contact is True

    assert result.message is not None


def test_valid_no_contact_decision():

    result = proactive_agent.no_contact(
        "Nothing meaningful to report"
    )

    assert result.should_contact is False

    assert result.message is None


@pytest.mark.parametrize(
    "message",
    [None, "", "   ", "x" * 801],
)
def test_invalid_contact_message(message):

    with pytest.raises(ValidationError):

        proactive_agent.ProactiveDecision(
            should_contact=True,
            category="training",
            reason="Progress",
            message=message,
        )


def test_no_contact_cannot_include_message():

    with pytest.raises(ValidationError):

        proactive_agent.ProactiveDecision(
            should_contact=False,
            category="general",
            reason="No reason",
            message="Hello",
        )


def test_unknown_category_rejected():

    with pytest.raises(ValidationError):

        proactive_agent.ProactiveDecision(
            should_contact=True,
            category="unknown",
            reason="Progress",
            message="Hello",
        )


def test_unexpected_fields_rejected():

    with pytest.raises(ValidationError):

        proactive_agent.ProactiveDecision.model_validate({
            "should_contact": False,
            "category": "general",
            "reason": "No reason",
            "message": None,
            "override_permission": True,
        })


def test_disabled_user_never_calls_model(
    monkeypatch,
):

    monkeypatch.setattr(
        proactive_agent,
        "check_contact_permission",
        lambda **kwargs: permission(False),
    )

    def unexpected_call(*args, **kwargs):

        pytest.fail(
            "Disabled user must not trigger model"
        )

    monkeypatch.setattr(
        proactive_agent,
        "build_proactive_context",
        unexpected_call,
    )

    monkeypatch.setattr(
        proactive_agent,
        "request_proactive_decision",
        unexpected_call,
    )

    result = (
        proactive_agent.evaluate_proactive_contact(1)
    )

    assert result["model_called"] is False

    assert result["decision"]["should_contact"] is False


def test_model_can_choose_silence(
    monkeypatch,
):

    monkeypatch.setattr(
        proactive_agent,
        "check_contact_permission",
        lambda **kwargs: permission(),
    )

    monkeypatch.setattr(
        proactive_agent,
        "build_proactive_context",
        lambda *args: {},
    )

    monkeypatch.setattr(
        proactive_agent,
        "request_proactive_decision",
        lambda context: decision(False),
    )

    result = (
        proactive_agent.evaluate_proactive_contact(1)
    )

    assert result["model_called"] is True

    assert result["decision"]["should_contact"] is False


def test_allowed_contact(
    monkeypatch,
):

    categories = []

    def check(**kwargs):

        categories.append(
            kwargs["category"]
        )

        return permission()

    monkeypatch.setattr(
        proactive_agent,
        "check_contact_permission",
        check,
    )

    monkeypatch.setattr(
        proactive_agent,
        "build_proactive_context",
        lambda *args: {},
    )

    monkeypatch.setattr(
        proactive_agent,
        "request_proactive_decision",
        lambda context: decision(),
    )

    result = (
        proactive_agent.evaluate_proactive_contact(1)
    )

    assert result["decision"]["should_contact"] is True

    assert categories == [
        "general",
        "training",
    ]


def test_nutrition_permission_checked_separately(
    monkeypatch,
):

    def check(**kwargs):

        return permission(
            allowed=kwargs["category"] != "nutrition"
        )

    monkeypatch.setattr(
        proactive_agent,
        "check_contact_permission",
        check,
    )

    monkeypatch.setattr(
        proactive_agent,
        "build_proactive_context",
        lambda *args: {},
    )

    monkeypatch.setattr(
        proactive_agent,
        "request_proactive_decision",
        lambda context: decision(
            category="nutrition"
        ),
    )

    result = (
        proactive_agent.evaluate_proactive_contact(1)
    )

    assert result["decision"]["should_contact"] is False

    assert result["decision"]["message"] is None


def test_permission_withdrawn_during_evaluation(
    monkeypatch,
):

    permissions = iter([
        permission(True),
        permission(False),
    ])

    monkeypatch.setattr(
        proactive_agent,
        "check_contact_permission",
        lambda **kwargs: next(permissions),
    )

    monkeypatch.setattr(
        proactive_agent,
        "build_proactive_context",
        lambda *args: {},
    )

    monkeypatch.setattr(
        proactive_agent,
        "request_proactive_decision",
        lambda context: decision(),
    )

    result = (
        proactive_agent.evaluate_proactive_contact(1)
    )

    assert result["decision"]["should_contact"] is False


def test_new_message_invalidates_decision(
    monkeypatch,
):

    permissions = iter([
        permission(message_id=10),
        permission(message_id=11),
    ])

    monkeypatch.setattr(
        proactive_agent,
        "check_contact_permission",
        lambda **kwargs: next(permissions),
    )

    monkeypatch.setattr(
        proactive_agent,
        "build_proactive_context",
        lambda *args: {},
    )

    monkeypatch.setattr(
        proactive_agent,
        "request_proactive_decision",
        lambda context: decision(),
    )

    result = (
        proactive_agent.evaluate_proactive_contact(1)
    )

    assert result["decision"]["should_contact"] is False

    assert result["decision"]["message"] is None


def test_model_failure_does_not_generate_message(
    monkeypatch,
):

    monkeypatch.setattr(
        proactive_agent,
        "check_contact_permission",
        lambda **kwargs: permission(),
    )

    monkeypatch.setattr(
        proactive_agent,
        "build_proactive_context",
        lambda *args: {},
    )

    def fail(context):

        raise RuntimeError(
            "Model unavailable"
        )

    monkeypatch.setattr(
        proactive_agent,
        "request_proactive_decision",
        fail,
    )

    with pytest.raises(RuntimeError):

        proactive_agent.evaluate_proactive_contact(1)


def test_context_compaction_preserves_core_signals():

    context = {
        "recent_conversation": [
            {
                "content": "x" * 2000
            }
            for _ in range(20)
        ],

        "fitness_analysis": {
            "observations": {
                "training": ["Progress"]
            },

            "data_availability": {
                "training": True
            },

            "large_data": "x" * 50000,
        },
    }

    result = proactive_agent.serialise_context(
        context
    )

    assert len(result) <= (
        proactive_agent.MAX_CONTEXT_CHARACTERS
    )

    assert "Progress" in result

    assert "context_compacted" in result

    assert "large_data" not in result


def test_oversized_context_rejected():

    context = {
        "recent_conversation": [],

        "fitness_analysis": {
            "observations": {
                "training": "x" * 70000
            },
        },
    }

    with pytest.raises(ValueError):

        proactive_agent.serialise_context(
            context
        )