import logging
import tempfile
import threading
import time

from video_download import (
    download_video,
    VideoDownloadError,
)

from video_failures import failure_message

from video_feedback import (
    deliver_next_feedback,
    recover_feedback,
)

from video_operations import (
    claim_next_video,
    complete_analysis,
    expire_videos,
    recover_interrupted_videos,
)

from video_runner import (
    failed_result,
    run_video_analysis,
)


logger = logging.getLogger(__name__)

POLL_INTERVAL = 1.0

RECOVERY_INTERVAL = 30.0


def process_video(task):

    started = time.monotonic()

    try:

        with tempfile.TemporaryDirectory(
            prefix="workout-video-"
        ) as directory:

            download_started = time.monotonic()

            path = download_video(
                task,
                directory,
            )

            logger.info(
                "Video %s download_seconds=%.3f",
                task["id"],
                time.monotonic() - download_started,
            )

            analysis_started = time.monotonic()

            result = run_video_analysis(
                path,
                task["exercise_name"],
            )

            logger.info(
                "Video %s analysis_seconds=%.3f",
                task["id"],
                time.monotonic() - analysis_started,
            )

    except VideoDownloadError as error:

        logger.warning(
            "Video %s download failed: %s",
            task["id"],
            error.code,
        )

        result = failed_result(
            failure_message(error.code)
        )

    except Exception as error:

        logger.warning(
            "Video %s processing failed: %s",
            task["id"],
            type(error).__name__,
        )

        result = failed_result(
            "I couldn't retrieve or analyse this video. "
            "Please try sending a shorter, clearer clip."
        )

    persistence_started = time.monotonic()

    completed = complete_analysis(
        task,
        result,
    )

    logger.info(
        "Video %s persistence_seconds=%.3f "
        "processing_seconds=%.3f status=%s",
        task["id"],
        time.monotonic() - persistence_started,
        time.monotonic() - started,
        completed["status"],
    )

    return completed


class VideoWorker:

    def __init__(self):

        self.stop_event = threading.Event()

        self.thread = None

    def start(self):

        if (
            self.thread is not None
            and self.thread.is_alive()
        ):

            return

        self.stop_event.clear()

        self.thread = threading.Thread(
            target=self.run,
            name="video-worker",
            daemon=True,
        )

        self.thread.start()

        logger.info("Video worker started")

    def run_once(self):

        expire_videos()

        delivered = deliver_next_feedback()

        task = claim_next_video()

        if task is None:

            return delivered

        result = process_video(task)

        logger.info(
            "Video %s finished: %s",
            task["id"],
            result["status"],
        )

        return True

    def run(self):

        next_recovery = 0.0

        while not self.stop_event.is_set():

            try:

                now = time.monotonic()

                if now >= next_recovery:

                    recover_interrupted_videos()

                    recover_feedback()

                    next_recovery = (
                        now + RECOVERY_INTERVAL
                    )

                processed = self.run_once()

                if processed:

                    continue

            except Exception as error:

                logger.error(
                    "Video worker error: %s",
                    type(error).__name__,
                )

            self.stop_event.wait(
                POLL_INTERVAL
            )

    def stop(self):

        self.stop_event.set()

        if self.thread is not None:

            self.thread.join()

            self.thread = None

        logger.info("Video worker stopped")