import os

from video_download import (
    validate_download_url,
    VideoDownloadError,
)

from video_runner import MAX_VIDEO_BYTES

from video_operations import (
    SUPPORTED_CONTENT_TYPES,
    MAX_ATTACHMENTS_PER_MESSAGE,
)


def extract_video_parts(parts):

    attachments = []

    rejected = 0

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

            rejected += 1

            continue

        if content_type not in SUPPORTED_CONTENT_TYPES:

            rejected += 1

            continue

        if len(attachments) >= MAX_ATTACHMENTS_PER_MESSAGE:

            rejected += 1

            continue

        size = part.get("size_bytes")

        if size is not None:

            if (
                type(size) is not int
                or not 0 < size <= MAX_VIDEO_BYTES
            ):

                rejected += 1

                continue

        url = part.get("url")

        try:

            validate_download_url(url)

        except VideoDownloadError:

            rejected += 1

            continue

        attachments.append({
            "attachment_index": len(attachments),
            "media_url": url,
            "content_type": content_type,
        })

    return attachments, rejected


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
            "The exercise has not been visually identified.]"
        )

    if rejected:

        sections.append(
            f"[Messaging system: {rejected} video "
            "attachment(s) could not be accepted. "
            "Do not claim to have analysed them.]"
        )

    return "\n\n".join(sections)