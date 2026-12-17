import ast
import shutil

from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parent

BACKUP = ROOT.parent / (
    "workout_stage17_safety_backup_"
    + datetime.now().strftime("%Y%m%d_%H%M%S")
)

changes = {}


def read(filename):

    if filename in changes:
        return changes[filename]

    return (ROOT / filename).read_text(
        encoding="utf-8-sig"
    )


def replace(filename, old, new, expected=1):

    content = read(filename)

    count = content.count(old)

    if count != expected:

        raise RuntimeError(
            f"{filename}: expected {expected} "
            f"matches, found {count}"
        )

    changes[filename] = content.replace(
        old,
        new,
    )


# ============================================================
# Count uncertain delivery attempts towards contact limits
# ============================================================

replace(
    "proactive_policy.py",
    "AND processing_status = 'completed'",
    """AND (
                processing_status = 'completed'
                OR (
                    processing_status = 'failed'
                    AND (
                        last_error LIKE
                            'proactive:DeliveryUncertain:%'
                        OR last_error =
                            'proactive:InterruptedDeliveryUncertain'
                    )
                )
            )""",
    expected=3,
)


# ============================================================
# Fair scheduling for temporarily blocked users
# ============================================================

replace(
    "proactive_delivery.py",
    "MESSAGE_EXPIRY_MINUTES = 30",
    """MESSAGE_EXPIRY_MINUTES = 30

BLOCKED_RECHECK_MINUTES = 30""",
)

replace(
    "proactive_delivery.py",
    """        if not permission["allowed"]:

            conn.commit()

            return None""",
    """        if not permission["allowed"]:

            next_check = format_utc(
                now + timedelta(
                    minutes=BLOCKED_RECHECK_MINUTES
                )
            )

            conn.execute(
                '''
                INSERT INTO proactive_schedule (
                    user_id,
                    evaluation_token,
                    next_evaluation_at
                )
                VALUES (?, NULL, ?)

                ON CONFLICT(user_id)
                DO UPDATE SET
                    next_evaluation_at = MAX(
                        proactive_schedule.next_evaluation_at,
                        excluded.next_evaluation_at
                    )
                ''',
                (user_id, next_check),
            )

            conn.commit()

            return None""",
)


# ============================================================
# Prevent stale model evaluations from being queued
# ============================================================

replace(
    "proactive_delivery.py",
    """        if schedule is None:

            conn.commit()

            return None""",
    """        if (
            schedule is None
            or schedule["next_evaluation_at"]
                <= format_utc(now)
        ):

            conn.commit()

            return None""",
)


# ============================================================
# Do not process an ordinary reply during an active
# proactive delivery attempt.
# ============================================================

replace(
    "message_handler.py",
    """                        AND active.role = 'user'
                        AND active.channel = 'linq'
                        AND active.processing_status = 'processing'""",
    """                        AND active.channel = 'linq'
                        AND active.processing_status = 'processing'

                        AND (
                            active.role = 'user'
                            OR (
                                active.role = 'assistant'
                                AND active.external_id LIKE
                                    'linq:proactive:%'
                            )
                        )""",
)


# ============================================================
# Explicit global switch for the proactive worker
# ============================================================

replace(
    "proactive_worker.py",
    "import logging",
    """import logging
import os""",
)

replace(
    "proactive_worker.py",
    """    def run_once(self):

        recover_interrupted_contacts()""",
    """    def run_once(self):

        if os.getenv(
            "WORKOUT_PROACTIVE_ENABLED",
            "false",
        ).lower() != "true":

            return

        recover_interrupted_contacts()""",
)


# ============================================================
# Validate and back up
# ============================================================

for filename, content in changes.items():

    ast.parse(
        content,
        filename=filename,
    )


BACKUP.mkdir(
    parents=True,
    exist_ok=False,
)

for filename in changes:

    shutil.copy2(
        ROOT / filename,
        BACKUP / filename,
    )


try:

    for filename, content in changes.items():

        (ROOT / filename).write_text(
            content,
            encoding="utf-8",
        )

        print("UPDATED:", filename)

except Exception:

    for filename in changes:

        shutil.copy2(
            BACKUP / filename,
            ROOT / filename,
        )

    raise


print("STAGE 17 SAFETY UPGRADE SUCCESS")
print("Backup:", BACKUP)
print("Production database unchanged")