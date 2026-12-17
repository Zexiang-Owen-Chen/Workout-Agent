import ast
import re
import shutil

from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parent

BACKUP = ROOT.parent / (
    "workout_stage18_backup_"
    + datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )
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


replace_once(
    "agent_tools.py",

    "from agent_preference_tools import (",

    """from agent_science_tools import (
    SCIENCE_TOOL_MODELS,
    SCIENCE_TOOL_DESCRIPTIONS,
    SCIENCE_TOOL_HANDLERS,
)

from agent_preference_tools import (""",
)


replace_once(
    "agent_tools.py",

    "TOOLS = [",

    """TOOL_MODELS.update(
    SCIENCE_TOOL_MODELS
)

TOOL_DESCRIPTIONS.update(
    SCIENCE_TOOL_DESCRIPTIONS
)

TOOLS = [""",
)


replace_once(
    "agent_tools.py",

    "NO_ARGUMENT_TOOLS = {",

    """TOOL_HANDLERS.update(
    SCIENCE_TOOL_HANDLERS
)

NO_ARGUMENT_TOOLS = {""",
)


replace_once(
    "tests/test_agent_tools.py",

    "EXPECTED_READ_TOOLS = {",

    """EXPECTED_READ_TOOLS = {
    "search_science",""",
)


filename = "tests/test_agent_memory.py"

updated, count = re.subn(
    r"assert len\(names\)\s*==\s*25\b",

    "assert len(names) == 26",

    read(filename),
)

if count != 1:

    raise RuntimeError(
        "Unexpected tool count assertion"
    )

changes[filename] = updated


filename = "agent_policy.py"

changes[filename] = (
    read(filename)

    + "\n\n"
    + "from scientific_policy import "
    + "SCIENTIFIC_EVIDENCE_POLICY\n"

    + "\n"
    + "SYSTEM_PROMPT += "
    + "SCIENTIFIC_EVIDENCE_POLICY\n"
)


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

    destination = BACKUP / filename

    destination.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    shutil.copy2(
        ROOT / filename,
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
print("STAGE 18 UPGRADE SUCCESS")
print("Expected tools: 26")
print("Backup:", BACKUP)
print("Database unchanged")