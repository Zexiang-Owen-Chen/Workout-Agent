import os

from collections import Counter

from video_download import (
    validate_download_url,
    VideoDownloadError,
)

from video_runner import MAX_VIDEO_BYTES

from video_operations import (
    SUPPORTED_CONTENT_TYPES,
    MAX_ATTACHMENTS_PER_MESSAGE,
)


MAX_VIDEO_MIB = MAX_VIDEO_BYTES // (1024 * 1024)


REJECTION_MESSAGES = {
    "video_disabled": (
        "Video analysis is temporarily unavailable. "
        "Please try again later."
    ),
    "unsupported_format": (
        "This video format is not supported. "
        "Please send an MP4 or MOV video."
    ),
    "too_many_attachments": (
        f"Please send no more than "
        f"{MAX_ATTACHMENTS_PER_MESSAGE} videos per message."
    ),
    "invalid_size": (
        "The video file appears to be empty or invalid. "
        "Please export it again and resend it."
    ),
    "file_too_large": (
        f"The video exceeds the {MAX_VIDEO_MIB} MiB "
        "file size limit. Please shorten or compress "
        "the video before sending it again."
    ),
    "media_unavailable": (
        "The video could not be accessed securely. "
        "Please resend it as a video attachment."
    ),
}


class VideoRejections(int):

    def __new__(cls, reasons):

        instance = super().__new__(
            cls,
            len(reasons),
        )

        instance.reasons = tuple(reasons)

        return instance


def extract_video_parts(parts):

    attachments = []

    rejection_reasons = []

    for part in parts:

        if not isinstance(part, dict):

            continue

        if part.get("type") != "media":

            continue

        content_type = part.get("mime_type")

        if (
            not isinstance(content_type, str)
            or not content_type.startswith("video/")
        ):

            continue

        if (
            os.getenv(
                "WORKOUT_VIDEO_ENABLED",
                "false",
            ).lower() != "true"
        ):

            rejection_reasons.append(
                "video_disabled"
            )

            continue

        if content_type not in SUPPORTED_CONTENT_TYPES:

            rejection_reasons.append(
                "unsupported_format"
            )

            continue

        if len(attachments) >= MAX_ATTACHMENTS_PER_MESSAGE:

            rejection_reasons.append(
                "too_many_attachments"
            )

            continue

        size = part.get("size_bytes")

        if size is not None:

            if type(size) is not int or size <= 0:

                rejection_reasons.append(
                    "invalid_size"
                )

                continue

            if size > MAX_VIDEO_BYTES:

                rejection_reasons.append(
                    "file_too_large"
                )

                continue

        url = part.get("url")

        try:

            validate_download_url(url)

        except VideoDownloadError:

            rejection_reasons.append(
                "media_unavailable"
            )

            continue

        attachments.append({
            "attachment_index": len(attachments),
            "media_url": url,
            "content_type": content_type,
        })

    return (
        attachments,
        VideoRejections(rejection_reasons),
    )


def build_video_message(text, attachments, rejected):

    sections = []

    if text:

        sections.append(text)

    if attachments:

        sections.append(
            f"[Messaging system: {len(attachments)} "
            "video attachment(s) received. "
            "Use query_videos to retrieve their IDs "
            "and processing status. "
            "If the user's analysis intent and supported "
            "exercise are clear, call analyse_video "
            "without requesting another confirmation. "
            "Ask only when genuinely uncertain. "
            "Respect explicit requests not to analyse yet. "
            "The exercise has not been visually identified. "
            "Supported exercises are squat and pushup. "
            "The analysis does not measure bar path "
            "or diagnose injuries.]"
        )

    if rejected:

        reasons = getattr(
            rejected,
            "reasons",
            (),
        )

        counts = Counter(reasons)

        details = []

        for reason, count in counts.items():

            explanation = REJECTION_MESSAGES.get(
                reason,
                "The video could not be accepted.",
            )

            details.append(
                f"{count} attachment(s): {explanation}"
            )

        if not details:

            details.append(
                "The video could not be accepted. "
                "Please try sending it again."
            )

        sections.append(
            f"[Messaging system: {int(rejected)} video "
            "attachment(s) could not be accepted. "
            + " ".join(details)
            + " Explain the specific rejection reason "
            "and practical next step to the user in "
            "their language. Do not merely say that "
            "the video is inaccessible. Do not claim "
            "to have analysed rejected attachments. "
            "If other attachments were accepted, "
            "handle those separately.]"
        )

    return "\n\n".join(sections)