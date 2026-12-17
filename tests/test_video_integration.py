import json

import pytest

import video_ingress
import video_feedback
import video_runner
import agent_tools


@pytest.fixture
def enabled(monkeypatch):

    monkeypatch.setenv(
        "WORKOUT_VIDEO_ENABLED",
        "true",
    )

    monkeypatch.setenv(
        "LINQ_MEDIA_ALLOWED_HOSTS",
        "cdn.linqapp.com",
    )


def media(**changes):

    part = {
        "type": "media",
        "mime_type": "video/mp4",
        "url": "https://cdn.linqapp.com/test.mp4",
        "size_bytes": 1000,
    }

    part.update(changes)

    return part


def test_valid_video(enabled):

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [media()]
        )
    )

    assert len(attachments) == 1

    assert rejected == 0

    assert attachments[0]["attachment_index"] == 0


def test_video_only_message(enabled):

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [media()]
        )
    )

    text = video_ingress.build_video_message(
        "",
        attachments,
        rejected,
    )

    assert "video attachment" in text

    assert "cdn.linqapp.com" not in text


@pytest.mark.parametrize(
    "changes",
    [
        {"url": "https://evil.example/video.mp4"},
        {"url": "http://cdn.linqapp.com/video.mp4"},
        {"url": "https://cdn.linqapp.com.evil.example/video"},
        {"mime_type": "video/unsupported"},
        {"size_bytes": -1},
        {"size_bytes": 0},
        {"size_bytes": True},
        {"size_bytes": 100 * 1024 * 1024 + 1},
    ],
)
def test_reject_invalid_media(enabled, changes):

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [media(**changes)]
        )
    )

    assert attachments == []

    assert rejected == 1


def test_disabled_video(monkeypatch):

    monkeypatch.setenv(
        "WORKOUT_VIDEO_ENABLED",
        "false",
    )

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [media()]
        )
    )

    assert attachments == []

    assert rejected == 1


def test_attachment_limit(enabled):

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [media() for _ in range(5)]
        )
    )

    assert len(attachments) == 3

    assert rejected == 2


def test_text_preserved():

    assert video_ingress.build_video_message(
        "Hello",
        [],
        0,
    ) == "Hello"


def test_video_tools_registered():

    names = {
        tool["function"]["name"]
        for tool in agent_tools.TOOLS
    }

    assert {
        "query_videos",
        "analyse_video",
        "get_video_analysis",
        "cancel_video_analysis",
    } <= names


def test_video_tool_schema_privacy():

    for tool in agent_tools.TOOLS:

        if tool["function"]["name"] in {
            "query_videos",
            "analyse_video",
            "get_video_analysis",
            "cancel_video_analysis",
        }:

            schema = json.dumps(
                tool["function"]["parameters"]
            )

            assert '"user_id"' not in schema

            assert '"media_url"' not in schema

            assert '"claim_token"' not in schema


def test_nullable_scores():

    result = {
        "status": "done",
        "quality": "partial",
        "confidence": 0.5,
        "rep_count": 1,
        "overall_score": None,
        "summary": "Limited visibility.",
        "reps": [
            {
                "rep_number": 1,
                "score": None,
                "metrics": {},
                "issues": [],
            }
        ],
    }

    validated = video_runner.validate_result(
        result
    )

    assert validated["overall_score"] is None

    assert validated["reps"][0]["score"] is None


def test_debug_removed():

    result = {
        "status": "done",
        "quality": "good",
        "confidence": 0.9,
        "rep_count": 0,
        "overall_score": None,
        "summary": "No repetitions detected.",
        "reps": [],
        "debug": {
            "angles": [float("nan")],
        },
    }

    validated = video_runner.validate_result(
        result
    )

    assert "debug" not in validated


def test_feedback_unknown_score():

    text = video_feedback.build_feedback(
        {
            "status": "done",
            "rep_count": 2,
            "overall_score": None,
            "confidence": 0.5,
            "reps": [],
        },
        "squat",
    )

    assert "Detected repetitions: 2" in text

    assert "/100" not in text

    assert "reliability" in text


def test_feedback_repeated_issues():

    text = video_feedback.build_feedback(
        {
            "status": "done",
            "rep_count": 2,
            "overall_score": 75,
            "confidence": 0.9,
            "reps": [
                {"score": 75, "issues": ["Limited depth"]},
                {"score": 75, "issues": ["Limited depth"]},
            ],
        },
        "squat",
    )

    assert "Limited depth (2 reps)" in text

    assert "75/100" in text

    assert "haven't changed your workout log" in text


def test_failed_feedback():

    text = video_feedback.build_feedback(
        {"status": "failed"},
        "pushup",
    )

    assert "couldn't reliably analyse" in text