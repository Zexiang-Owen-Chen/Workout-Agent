import pytest

from video_failures import (
    FAILURE_MESSAGES,
    failure_message,
)

from video_feedback import build_feedback

from video_runner import failed_result

from video_download import VideoDownloadError


@pytest.mark.parametrize(
    "code",
    list(FAILURE_MESSAGES),
)
def test_specific_failure_feedback(code):

    reason = failure_message(code)

    result = failed_result(reason)

    assert build_feedback(
        result,
        "squat",
    ) == reason


def test_unknown_failure_code():

    assert failure_message("unknown") == (
        FAILURE_MESSAGES["analysis_failed"]
    )


def test_internal_error_not_exposed():

    result = failed_result(
        "Internal failure at C:/private/video.mov"
    )

    feedback = build_feedback(
        result,
        "squat",
    )

    assert "C:/private" not in feedback

    assert "couldn't reliably analyse" in feedback


def test_media_url_not_exposed():

    result = failed_result(
        "Download failed: https://private.example/video"
    )

    feedback = build_feedback(
        result,
        "pushup",
    )

    assert "private.example" not in feedback


def test_download_error_code():

    error = VideoDownloadError(
        "Internal detail",
        code="download_timeout",
    )

    assert error.code == "download_timeout"


def test_legacy_download_error():

    error = VideoDownloadError("Legacy error")

    assert error.code == "download_failed"


def test_expiry_feedback():

    feedback = build_feedback(
        failed_result(
            failure_message("expired")
        ),
        "squat",
    )

    assert "expired" in feedback

    assert "resend" in feedback


def test_interrupted_feedback():

    feedback = build_feedback(
        failed_result(
            failure_message("interrupted")
        ),
        "pushup",
    )

    assert "interrupted" in feedback

    assert "resend" in feedback


def test_failed_analysis_has_no_score():

    result = failed_result(
        failure_message("analysis_timeout")
    )

    assert result["overall_score"] is None

    assert result["rep_count"] is None

    assert result["reps"] == []
