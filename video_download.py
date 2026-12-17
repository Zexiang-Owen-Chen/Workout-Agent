import os
import time

from pathlib import Path
from urllib.parse import urlsplit

import httpx

from video_runner import MAX_VIDEO_BYTES

from video_failures import failure_message


DOWNLOAD_TIMEOUT = 45

CONTENT_EXTENSIONS = {
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/x-m4v": ".m4v",
}


class VideoDownloadError(RuntimeError):

    def __init__(self, message, code="download_failed"):

        super().__init__(message)

        self.code = code


def validate_download_url(url):

    if not isinstance(url, str):

        raise VideoDownloadError(
            "Invalid media URL"
        )

    if (
        len(url) > 8192
        or any(ord(c) <= 32 for c in url)
    ):

        raise VideoDownloadError(
            "Invalid media URL"
        )

    try:

        parsed = urlsplit(url)

        allowed_hosts = {
            host.strip().lower()
            for host in os.getenv(
                "LINQ_MEDIA_ALLOWED_HOSTS",
                "",
            ).split(",")
            if host.strip()
        }

        valid = (
            parsed.scheme == "https"
            and parsed.hostname in allowed_hosts
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and not parsed.fragment
        )

    except ValueError:

        valid = False

    if not valid:

        raise VideoDownloadError(
            "Untrusted media source",
            code="untrusted_source",
        )

    return url


def download_video(task, directory):

    url = validate_download_url(
        task["media_url"]
    )

    content_type = task["content_type"]

    extension = CONTENT_EXTENSIONS.get(
        content_type
    )

    if extension is None:

        raise VideoDownloadError(
            "Unsupported media type",
            code="unsupported_format",
        )

    path = Path(directory) / (
        "input" + extension
    )

    started = time.monotonic()

    total = 0

    try:

        with httpx.Client(
            timeout=httpx.Timeout(10.0),
            follow_redirects=False,
            trust_env=False,
        ) as client:

            with client.stream(
                "GET",
                url,
                headers={
                    "Accept": content_type,
                    "Accept-Encoding": "identity",
                },
            ) as response:

                if response.status_code in (
                    401, 403, 404, 410,
                ):

                    raise VideoDownloadError(
                        "Media unavailable",
                        code="media_unavailable",
                    )

                response.raise_for_status()

                actual_type = (
                    response.headers
                    .get("content-type", "")
                    .split(";")[0]
                    .strip()
                    .lower()
                )

                if actual_type not in (
                    content_type,
                    "application/octet-stream",
                ):

                    raise VideoDownloadError(
                        "Unexpected media type",
                        code="unsupported_format",
                    )

                declared_size = response.headers.get(
                    "content-length"
                )

                if declared_size is not None:

                    size = int(declared_size)

                    if size <= 0:

                        raise VideoDownloadError(
                            "Invalid media size",
                            code="invalid_size",
                        )

                    if size > MAX_VIDEO_BYTES:

                        raise VideoDownloadError(
                            "Video exceeds size limit",
                            code="file_too_large",
                        )

                with path.open("xb") as file:

                    for chunk in response.iter_bytes(
                        chunk_size=65536
                    ):

                        if (
                            time.monotonic() - started
                            > DOWNLOAD_TIMEOUT
                        ):

                            raise VideoDownloadError(
                                "Download timed out",
                                code="download_timeout",
                            )

                        total += len(chunk)

                        if total > MAX_VIDEO_BYTES:

                            raise VideoDownloadError(
                                "Video exceeds size limit",
                                code="file_too_large",
                            )

                        file.write(chunk)

        if total == 0:

            raise VideoDownloadError(
                "Empty video",
                code="invalid_size",
            )

        return path

    except VideoDownloadError:

        path.unlink(missing_ok=True)

        raise

    except httpx.TimeoutException:

        path.unlink(missing_ok=True)

        raise VideoDownloadError(
            failure_message("download_timeout"),
            code="download_timeout",
        ) from None

    except Exception:

        path.unlink(missing_ok=True)

        raise VideoDownloadError(
            failure_message("download_failed"),
            code="download_failed",
        ) from None