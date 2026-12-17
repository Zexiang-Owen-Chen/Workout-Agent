import logging
import tempfile
import threading
import time

from video_download import download_video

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

    try:

        with tempfile.TemporaryDirectory(
            prefix="workout-video-"
        ) as directory:

            path = download_video(
                task,
                directory,
            )

            result = run_video_analysis(
                path,
                task["exercise_name"],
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

    return complete_analysis(
        task,
        result,
    )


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