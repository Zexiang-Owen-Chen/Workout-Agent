import logging
import threading
import time

from concurrent.futures import ThreadPoolExecutor

from message_handler import (
    claim_next_message,
    process_claimed_message,
    recover_stale_messages
)


logger = logging.getLogger(__name__)

MAX_WORKERS = 4
POLL_INTERVAL = 1.0
RECOVERY_INTERVAL = 30.0


class MessageWorker:

    def __init__(self):

        self.stop_event = threading.Event()
        self.thread = None
        self.executor = None
        self.active_tasks = {}


    # ========================================================
    # Start worker
    # ========================================================

    def start(self) -> None:

        if self.thread is not None and self.thread.is_alive():
            return

        self.stop_event.clear()

        self.executor = ThreadPoolExecutor(
            max_workers=MAX_WORKERS,
            thread_name_prefix="workout-message"
        )

        self.thread = threading.Thread(
            target=self.run,
            name="message-dispatcher",
            daemon=True
        )

        self.thread.start()

        logger.info("Message worker started")


    # ========================================================
    # Collect completed tasks
    # ========================================================

    def collect_finished_tasks(self) -> None:

        finished = [
            future
            for future in self.active_tasks
            if future.done()
        ]

        for future in finished:

            message_id, started = self.active_tasks.pop(
                future
            )

            try:

                result = future.result()

                logger.info(
                    "Message %s finished: %s "
                    "worker_seconds=%.3f",
                    message_id,
                    result.get("status"),
                    time.monotonic() - started
                )

            except Exception as error:

                logger.error(
                    "Message %s worker error: %s",
                    message_id,
                    type(error).__name__
                )


    # ========================================================
    # Dispatch available messages
    # ========================================================

    def dispatch_messages(self) -> None:

        while (
            not self.stop_event.is_set()
            and len(self.active_tasks) < MAX_WORKERS
        ):

            task = claim_next_message()

            if task is None:
                break

            future = self.executor.submit(
                process_claimed_message,
                task
            )

            self.active_tasks[future] = (
                task["id"],
                time.monotonic(),
            )


    # ========================================================
    # Recover interrupted tasks
    # ========================================================

    def recover_messages(self) -> None:

        active_message_ids = {
            message_id
            for message_id, _ in self.active_tasks.values()
        }

        recovered = recover_stale_messages(
            active_message_ids=active_message_ids
        )

        if recovered:

            logger.warning(
                "Recovered %s interrupted messages",
                recovered
            )


    # ========================================================
    # Main worker loop
    # ========================================================

    def run(self) -> None:

        next_recovery = 0.0

        while not self.stop_event.is_set():

            try:

                self.collect_finished_tasks()

                now = time.monotonic()

                if now >= next_recovery:

                    self.recover_messages()

                    next_recovery = (
                        time.monotonic()
                        + RECOVERY_INTERVAL
                    )

                self.dispatch_messages()

            except Exception as error:

                logger.error(
                    "Message dispatcher error: %s",
                    type(error).__name__
                )

            self.stop_event.wait(POLL_INTERVAL)

        self.collect_finished_tasks()


    # ========================================================
    # Graceful shutdown
    # ========================================================

    def stop(self) -> None:

        self.stop_event.set()

        if self.thread is not None:

            self.thread.join()

        if self.executor is not None:

            self.executor.shutdown(
                wait=True,
                cancel_futures=False
            )

        self.collect_finished_tasks()

        self.active_tasks.clear()

        self.thread = None
        self.executor = None

        logger.info("Message worker stopped")