import logging
import os
import threading

from proactive_agent import evaluate_proactive_contact

from proactive_delivery import (
    claim_evaluation,
    queue_contact,
    claim_next_contact,
    deliver_contact,
    recover_interrupted_contacts,
    get_candidate_users,
)


logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 60

MAX_EVALUATIONS_PER_CYCLE = 20

MAX_DELIVERIES_PER_CYCLE = 20


class ProactiveWorker:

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
            name="proactive-worker",
            daemon=True,
        )

        self.thread.start()

        logger.info(
            "Proactive worker started"
        )

    def process_deliveries(self):

        for _ in range(
            MAX_DELIVERIES_PER_CYCLE
        ):

            if self.stop_event.is_set():
                return

            task = claim_next_contact()

            if task is None:
                return

            try:

                result = deliver_contact(task)

                logger.info(
                    "Proactive message %s: %s",
                    task["id"],
                    result,
                )

            except Exception as error:

                logger.error(
                    "Proactive delivery error: %s",
                    type(error).__name__,
                )

    def process_evaluations(self):

        candidates = get_candidate_users(
            limit=MAX_EVALUATIONS_PER_CYCLE
        )

        for user_id in candidates:

            if self.stop_event.is_set():
                return

            try:

                claim = claim_evaluation(
                    user_id
                )

                if claim is None:
                    continue

                evaluation = evaluate_proactive_contact(
                    user_id
                )

                if self.stop_event.is_set():
                    return

                queue_contact(
                    claim,
                    evaluation,
                )

            except Exception as error:

                logger.warning(
                    "Proactive evaluation error: %s",
                    type(error).__name__,
                )

    def run_once(self):

        if os.getenv(
            "WORKOUT_PROACTIVE_ENABLED",
            "false",
        ).lower() != "true":

            return

        recover_interrupted_contacts()

        self.process_deliveries()

        self.process_evaluations()

        self.process_deliveries()

    def run(self):

        while not self.stop_event.is_set():

            try:

                self.run_once()

            except Exception as error:

                logger.error(
                    "Proactive worker error: %s",
                    type(error).__name__,
                )

            self.stop_event.wait(
                POLL_INTERVAL_SECONDS
            )

    def stop(self):

        self.stop_event.set()

        if self.thread is not None:

            self.thread.join()

        self.thread = None

        logger.info(
            "Proactive worker stopped"
        )