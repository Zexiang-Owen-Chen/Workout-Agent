import ast
import re
import shutil

from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parent

BACKUP = ROOT.parent / (
    "workout_stage17_backup_"
    + datetime.now().strftime("%Y%m%d_%H%M%S")
)

changes = {}


def read(filename):

    if filename in changes:
        return changes[filename]

    return (ROOT / filename).read_text(
        encoding="utf-8-sig"
    )


def replace_once(filename, old, new):

    content = read(filename)

    if content.count(old) != 1:

        raise RuntimeError(
            f"Unexpected source structure: "
            f"{filename}: {old[:80]}"
        )

    changes[filename] = content.replace(
        old,
        new,
        1,
    )


# ============================================================
# Database schema v4
# ============================================================

replace_once(
    "database.py",
    "SCHEMA_VERSION = 3",
    "SCHEMA_VERSION = 4",
)

schema = '''
SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS proactive_schedule (
    user_id INTEGER PRIMARY KEY
        REFERENCES users(id) ON DELETE CASCADE,

    evaluation_token TEXT,

    next_evaluation_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS proactive_deliveries (
    message_id INTEGER PRIMARY KEY
        REFERENCES messages(id) ON DELETE CASCADE,

    user_id INTEGER NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,

    category TEXT NOT NULL CHECK (
        category IN (
            'general',
            'training',
            'recovery',
            'nutrition',
            'goal_progress',
            'check_in'
        )
    ),

    source_message_id INTEGER
        REFERENCES messages(id) ON DELETE SET NULL,

    recipient TEXT NOT NULL,

    expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_proactive_schedule_due
    ON proactive_schedule(next_evaluation_at);

CREATE INDEX IF NOT EXISTS idx_proactive_deliveries_user
    ON proactive_deliveries(user_id, message_id);
"""


'''

replace_once(
    "database.py",
    "def init_db():",
    schema + "def init_db():",
)

replace_once(
    "database.py",
    "        _install_validation_triggers(conn)",
    """
        _execute_statements(
            conn,
            SCHEMA_V4,
        )

        _install_validation_triggers(conn)""".lstrip("\n"),
)


# ============================================================
# Tool registration
# ============================================================

replace_once(
    "agent_tools.py",
    "from agent_goal_tools import (",
    """from agent_preference_tools import (
    PREFERENCE_TOOL_MODELS,
    PREFERENCE_TOOL_DESCRIPTIONS,
    PREFERENCE_TOOL_HANDLERS,
    PREFERENCE_WRITE_TOOLS,
)

from agent_goal_tools import (""",
)

replace_once(
    "agent_tools.py",
    "TOOLS = [",
    """TOOL_MODELS.update(PREFERENCE_TOOL_MODELS)

TOOL_DESCRIPTIONS.update(
    PREFERENCE_TOOL_DESCRIPTIONS
)

WRITE_TOOLS.update(PREFERENCE_WRITE_TOOLS)

TOOLS = [""",
)

replace_once(
    "agent_tools.py",
    "NO_ARGUMENT_TOOLS = {",
    """TOOL_HANDLERS.update(
    PREFERENCE_TOOL_HANDLERS
)

NO_ARGUMENT_TOOLS = {""",
)


# ============================================================
# Existing registry tests
# ============================================================

replace_once(
    "tests/test_agent_tools.py",
    "EXPECTED_READ_TOOLS = {",
    """EXPECTED_READ_TOOLS = {
    "get_preferences",""",
)

replace_once(
    "tests/test_agent_tools.py",
    "EXPECTED_WRITE_TOOLS = {",
    """EXPECTED_WRITE_TOOLS = {
    "update_preferences",""",
)

filename = "tests/test_agent_memory.py"

content = read(filename)

pattern = r"assert len\(names\)\s*==\s*23\b"

updated, count = re.subn(
    pattern,
    "assert len(names) == 25",
    content,
)

if count != 1:

    raise RuntimeError(
        "Unexpected tool count assertion"
    )

changes[filename] = updated


# ============================================================
# Agent behaviour
# ============================================================

policy = """

PROACTIVE_COMMUNICATION_POLICY = '''
Proactive communication preferences:

Use get_preferences to inspect the user's existing
communication preferences.

Use update_preferences only for decisions explicitly
confirmed by the user.

Proactive contact is disabled by default.

Do not treat ordinary conversation, fitness goals,
or silence as consent.

When naturally appropriate, briefly explain that you
can occasionally check in, celebrate progress, or offer
helpful reminders if the user wants this.

Do not repeatedly request permission.

If the user declines, respect that choice.

If the user asks you to stop contacting them proactively,
disable proactive_enabled immediately.

Nutrition reminders require separate explicit permission.

Distinguish proactive nutrition reminders from answering
nutrition questions during an ordinary conversation.

Never claim a preference was saved unless the tool
confirmed success.

Do not promise exact scheduled messages. A preferred
contact time is a preference, not a guaranteed appointment.

Do not tell the user that the proactive worker is active
unless its availability has been independently established.
'''

SYSTEM_PROMPT += "\\\\n\\\\n" + PROACTIVE_COMMUNICATION_POLICY
"""

# Use actual newline escapes in the generated Python source.

policy = policy.replace(
    '"\\\\\\\\n\\\\\\\\n"',
    '"\\\\n\\\\n"',
)

changes["agent_policy.py"] = (
    read("agent_policy.py")
    + policy
)


# ============================================================
# Application lifecycle
# ============================================================

replace_once(
    "main.py",
    "from dotenv import load_dotenv",
    """import os

from dotenv import load_dotenv""",
)

replace_once(
    "main.py",
    "from message_worker import MessageWorker",
    """from message_worker import MessageWorker
from proactive_worker import ProactiveWorker""",
)

replace_once(
    "main.py",
    """    worker.start()

    try:
        yield

    finally:
        await run_in_threadpool(worker.stop)""",
    """    proactive_worker = ProactiveWorker()

    app.state.proactive_worker = proactive_worker

    worker.start()

    try:

        if os.getenv(
            "WORKOUT_PROACTIVE_ENABLED",
            "false",
        ).lower() == "true":

            proactive_worker.start()

        yield

    finally:

        try:

            await run_in_threadpool(
                proactive_worker.stop
            )

        finally:

            await run_in_threadpool(
                worker.stop
            )""",
)


# ============================================================
# Environment configuration
# ============================================================

filename = ".env.example"

content = read(filename)

if "WORKOUT_PROACTIVE_ENABLED=" not in content:

    changes[filename] = (
        content.rstrip()
        + "\\n\\n"
        + "# Enable only after deployment validation\\n"
        + "WORKOUT_PROACTIVE_ENABLED=false\\n"
    )


# ============================================================
# Validate all changes before writing
# ============================================================

for filename, content in changes.items():

    if filename.endswith(".py"):

        ast.parse(
            content,
            filename=filename,
        )


BACKUP.mkdir(
    parents=True,
    exist_ok=False,
)

for filename in changes:

    source = ROOT / filename

    destination = BACKUP / filename

    destination.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    shutil.copy2(
        source,
        destination,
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


print()
print("STAGE 17 UPGRADE SUCCESS")
print("Backup:", BACKUP)
print("Database schema: v4")
print("Expected tools: 25")
print("Proactive worker: disabled by default")
print("Production database has not been modified")