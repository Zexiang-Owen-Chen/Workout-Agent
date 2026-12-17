import pytest

import video_ingress
import video_download
import video_runner


@pytest.fixture(autouse=True)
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
        "filename": "test.MOV",
        "mime_type": "video/quicktime",
        "size_bytes": 30916192,
        "url": "https://cdn.linqapp.com/test.MOV",
    }

    part.update(changes)

    return part


def test_shared_video_limit():

    expected = 100 * 1024 * 1024

    assert video_runner.MAX_VIDEO_BYTES == expected

    assert video_download.MAX_VIDEO_BYTES == expected

    assert video_ingress.MAX_VIDEO_BYTES == expected


def test_real_iphone_video_regression():

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [media()]
        )
    )

    assert len(attachments) == 1

    assert rejected == 0

    assert attachments[0]["content_type"] == (
        "video/quicktime"
    )


@pytest.mark.parametrize(
    "size",
    [
        1,
        25 * 1024 * 1024,
        30 * 1024 * 1024,
        99 * 1024 * 1024,
        100 * 1024 * 1024,
    ],
)
def test_valid_size_boundaries(size):

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [media(size_bytes=size)]
        )
    )

    assert len(attachments) == 1

    assert rejected == 0


def test_oversized_video_explanation():

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [
                media(
                    size_bytes=100 * 1024 * 1024 + 1
                )
            ]
        )
    )

    assert attachments == []

    assert rejected == 1

    assert rejected.reasons == (
        "file_too_large",
    )

    message = video_ingress.build_video_message(
        "",
        attachments,
        rejected,
    )

    assert "100 MiB" in message

    assert "shorten or compress" in message

    assert "cdn.linqapp.com" not in message


@pytest.mark.parametrize(
    "size",
    [-1, 0, True, "1000", 1.5],
)
def test_invalid_size_explanation(size):

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [media(size_bytes=size)]
        )
    )

    assert attachments == []

    assert rejected.reasons == (
        "invalid_size",
    )


def test_unsupported_format_explanation():

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [
                media(
                    mime_type="video/unsupported"
                )
            ]
        )
    )

    assert attachments == []

    assert rejected.reasons == (
        "unsupported_format",
    )

    message = video_ingress.build_video_message(
        "",
        attachments,
        rejected,
    )

    assert "MP4 or MOV" in message


def test_disabled_video_explanation(monkeypatch):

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

    assert rejected.reasons == (
        "video_disabled",
    )

    message = video_ingress.build_video_message(
        "",
        attachments,
        rejected,
    )

    assert "temporarily unavailable" in message


def test_attachment_limit_explanation():

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [media() for _ in range(5)]
        )
    )

    assert len(attachments) == 3

    assert rejected == 2

    assert rejected.reasons == (
        "too_many_attachments",
        "too_many_attachments",
    )

    message = video_ingress.build_video_message(
        "",
        attachments,
        rejected,
    )

    assert "no more than 3 videos" in message


def test_unsafe_url_not_disclosed():

    unsafe_url = (
        "https://evil.example/video"
        "?token=private-token"
    )

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [media(url=unsafe_url)]
        )
    )

    assert attachments == []

    assert rejected.reasons == (
        "media_unavailable",
    )

    message = video_ingress.build_video_message(
        "",
        attachments,
        rejected,
    )

    assert "private-token" not in message

    assert "evil.example" not in message

    assert "accessed securely" in message


def test_mixed_valid_and_invalid_attachments():

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [
                media(),
                media(
                    size_bytes=200 * 1024 * 1024
                ),
                media(
                    mime_type="video/unsupported"
                ),
            ]
        )
    )

    assert len(attachments) == 1

    assert rejected == 2

    assert set(rejected.reasons) == {
        "file_too_large",
        "unsupported_format",
    }

    message = video_ingress.build_video_message(
        "Analyse my squat",
        attachments,
        rejected,
    )

    assert "Analyse my squat" in message

    assert "query_videos" in message

    assert "100 MiB" in message

    assert "MP4 or MOV" in message

    assert "handle those separately" in message


def test_video_capability_boundaries():

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [media()]
        )
    )

    message = video_ingress.build_video_message(
        "",
        attachments,
        rejected,
    )

    assert "squat and pushup" in message

    assert "does not measure bar path" in message


def test_legacy_rejection_count():

    message = video_ingress.build_video_message(
        "",
        [],
        1,
    )

    assert "could not be accepted" in message


def test_non_video_media_ignored():

    attachments, rejected = (
        video_ingress.extract_video_parts(
            [
                media(mime_type="image/jpeg"),
                {"type": "text", "value": "Hello"},
            ]
        )
    )

    assert attachments == []

    assert rejected == 0


def test_text_only_message_unchanged():

    assert video_ingress.build_video_message(
        "Hello",
        [],
        0,
    ) == "Hello"