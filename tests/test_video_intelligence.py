import json

from types import SimpleNamespace

from unittest.mock import Mock

import pytest

import video_intelligence as intelligence

import video_feedback


@pytest.fixture
def analysis():

    return {
        "status": "done",
        "quality": "good",
        "confidence": 0.9,
        "rep_count": 2,
        "overall_score": 80,
        "summary": "Two repetitions detected.",
        "reps": [
            {
                "rep_number": 1,
                "score": 80,
                "metrics": {},
                "issues": ["Limited depth"],
            },
            {
                "rep_number": 2,
                "score": 80,
                "metrics": {},
                "issues": ["Limited depth"],
            },
        ],
    }


@pytest.fixture
def context(analysis):

    return {
        "exercise_name": "squat",
        "current_analysis": analysis,
        "previous_analyses": [],
        "recent_conversation": [],
        "fitness_context": {
            "goals": {
                "goals": [
                    {
                        "description": "Improve squat strength"
                    }
                ]
            }
        },
    }


@pytest.fixture
def mock_client(monkeypatch):

    client = Mock()

    monkeypatch.setattr(
        intelligence,
        "create_client",
        lambda: client,
    )

    monkeypatch.setenv(
        "OPENAI_MODEL",
        "test-model",
    )

    return client


def response(content, finish_reason="stop", calls=None):

    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason=finish_reason,
                message=SimpleNamespace(
                    content=content,
                    tool_calls=calls,
                ),
            )
        ]
    )


def test_compact_analysis(analysis):

    analysis["debug"] = {
        "private_path": "local-video.mp4"
    }

    result = intelligence.compact_analysis(
        analysis
    )

    assert "debug" not in result

    assert result["issue_frequencies"] == {
        "Limited depth": 2
    }

    assert result["rep_count"] == 2


def test_nullable_scores(analysis):

    analysis["overall_score"] = None

    result = intelligence.compact_analysis(
        analysis
    )

    assert result["overall_score"] is None


def test_rep_sampling(analysis):

    analysis["reps"] = [
        {
            "rep_number": index,
            "score": 80,
            "metrics": {},
            "issues": ["Limited depth"],
        }
        for index in range(1, 21)
    ]

    analysis["rep_count"] = 20

    result = intelligence.compact_analysis(
        analysis
    )

    assert len(result["reps"]) == 12

    assert result["total_rep_details"] == 20

    assert result["issue_frequencies"] == {
        "Limited depth": 20
    }


def test_ai_feedback(context, mock_client):

    mock_client.chat.completions.create.return_value = (
        response(
            "Focus on consistent squat depth."
        )
    )

    result = intelligence.request_video_feedback(
        context
    )

    assert result == (
        "Focus on consistent squat depth."
    )

    parameters = (
        mock_client.chat.completions.create
        .call_args.kwargs
    )

    payload = json.loads(
        parameters["messages"][1]["content"]
    )

    assert payload["exercise_name"] == "squat"

    assert payload["fitness_context"]["goals"]

    assert "tools" not in parameters

    mock_client.close.assert_called_once()


@pytest.mark.parametrize(
    "content,finish_reason,calls",
    [
        ("", "stop", None),
        ("   ", "stop", None),
        (None, "stop", None),
        ("Incomplete", "length", None),
        ("Blocked", "content_filter", None),
        ("Unexpected", "stop", [object()]),
        ("x" * 3000, "stop", None),
    ],
)
def test_invalid_ai_feedback(
    context,
    mock_client,
    content,
    finish_reason,
    calls,
):

    mock_client.chat.completions.create.return_value = (
        response(
            content,
            finish_reason,
            calls,
        )
    )

    with pytest.raises(RuntimeError):

        intelligence.request_video_feedback(
            context
        )

    mock_client.close.assert_called_once()


def test_model_failure(context, mock_client):

    mock_client.chat.completions.create.side_effect = (
        RuntimeError("Provider unavailable")
    )

    with pytest.raises(RuntimeError):

        intelligence.request_video_feedback(
            context
        )

    mock_client.close.assert_called_once()


def test_context_compaction(context):

    context["recent_conversation"] = [
        {"content": "x" * 10000}
        for _ in range(15)
    ]

    encoded = intelligence.serialise_context(
        context
    )

    assert len(encoded) <= (
        intelligence.MAX_CONTEXT_CHARACTERS
    )

    result = json.loads(encoded)

    assert result["context_compacted"] is True

    assert result["current_analysis"]["rep_count"] == 2


def test_context_never_drops_current_analysis(context):

    context["fitness_context"]["training"] = (
        "x" * 100000
    )

    encoded = intelligence.serialise_context(
        context
    )

    result = json.loads(encoded)

    assert result["current_analysis"] == (
        context["current_analysis"]
    )


def test_generate_feedback_pipeline(monkeypatch, context):

    task = {
        "user_id": 1,
        "attachment_id": 2,
        "message_id": 3,
    }

    builder = Mock(return_value=context)

    model = Mock(
        return_value="Personalised feedback"
    )

    monkeypatch.setattr(
        intelligence,
        "build_video_context",
        builder,
    )

    monkeypatch.setattr(
        intelligence,
        "request_video_feedback",
        model,
    )

    assert intelligence.generate_video_feedback(
        task
    ) == "Personalised feedback"

    builder.assert_called_once_with(task)

    model.assert_called_once_with(context)


def test_feedback_delivery_uses_ai(monkeypatch):

    task = {
        "attachment_id": 1,
        "content": "Template feedback",
    }

    personalised = {
        **task,
        "content": "AI personalised feedback",
    }

    monkeypatch.setattr(
        video_feedback,
        "claim_feedback",
        lambda: task,
    )

    prepare = Mock(
        return_value=personalised
    )

    deliver = Mock()

    monkeypatch.setattr(
        video_feedback,
        "prepare_personalised_feedback",
        prepare,
    )

    monkeypatch.setattr(
        video_feedback,
        "deliver_feedback",
        deliver,
    )

    assert video_feedback.deliver_next_feedback()

    prepare.assert_called_once_with(task)

    deliver.assert_called_once_with(personalised)


def test_cancelled_feedback_not_delivered(monkeypatch):

    task = {"attachment_id": 1}

    monkeypatch.setattr(
        video_feedback,
        "claim_feedback",
        lambda: task,
    )

    monkeypatch.setattr(
        video_feedback,
        "prepare_personalised_feedback",
        lambda task: None,
    )

    deliver = Mock()

    finalise = Mock()

    monkeypatch.setattr(
        video_feedback,
        "deliver_feedback",
        deliver,
    )

    monkeypatch.setattr(
        video_feedback,
        "finalise_feedback",
        finalise,
    )

    assert video_feedback.deliver_next_feedback()

    deliver.assert_not_called()

    finalise.assert_called_once_with(
        task,
        "cancelled",
    )