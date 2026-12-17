from pathlib import Path
from datetime import datetime
import ast
import shutil


ROOT = Path(__file__).resolve().parent

TOOLS_PATH = ROOT / "agent_tools.py"
AGENT_PATH = ROOT / "ai_agent.py"


def replace_once(text, old, new):

    count = text.count(old)

    if count != 1:

        raise RuntimeError(
            f"Expected exactly one matching section, "
            f"found {count}: {old[:100]}"
        )

    return text.replace(old, new, 1)


def upgrade_tools(text):

    text = replace_once(
        text,
        "import agent_operations",
        """import agent_operations

from agent_memory_tools import (
    MEMORY_TOOL_MODELS,
    MEMORY_TOOL_DESCRIPTIONS,
    MEMORY_TOOL_HANDLERS,
    MEMORY_WRITE_TOOLS,
)""",
    )

    text = replace_once(
        text,
        "TOOLS = [",
        """TOOL_MODELS.update(MEMORY_TOOL_MODELS)

TOOL_DESCRIPTIONS.update(
    MEMORY_TOOL_DESCRIPTIONS
)

WRITE_TOOLS.update(MEMORY_WRITE_TOOLS)

TOOLS = [""",
    )

    text = replace_once(
        text,
        "NO_ARGUMENT_TOOLS = {",
        """TOOL_HANDLERS.update(
    MEMORY_TOOL_HANDLERS
)

NO_ARGUMENT_TOOLS = {""",
    )

    text = replace_once(
        text,
        '    "image_url",\n    "source",',
        '''    "image_url",
    "source",
    "source_message_id",
    "supersedes_id",''',
    )

    return text


def upgrade_agent(text):

    text = replace_once(
        text,
        "from agent_policy import SYSTEM_PROMPT",
        """from agent_policy import SYSTEM_PROMPT

from memory_context import add_memory_context""",
    )

    text = replace_once(
        text,
        """For meals reported today without an exact consumption
time, the incoming message timestamp may be used
as the recording timestamp.""",
        """For meals without an exact consumption time,
record only the supported local consumption date.

Never provide logged_at in an AI tool call.
The server controls the recording timestamp.""",
    )

    text = replace_once(
        text,
        """    execution = load_or_create_execution(
        user_id=context.user_id,""",
        """    add_memory_context(
        initial_messages,
        context,
    )

    execution = load_or_create_execution(
        user_id=context.user_id,""",
    )

    return text


def main():

    original_tools = TOOLS_PATH.read_text(
        encoding="utf-8-sig"
    )

    original_agent = AGENT_PATH.read_text(
        encoding="utf-8-sig"
    )

    if (
        "from agent_memory_tools import"
        in original_tools
        or "from memory_context import"
        in original_agent
    ):

        raise RuntimeError(
            "Stage 15 integration appears to be "
            "already installed. No files changed."
        )

    updated_tools = upgrade_tools(
        original_tools
    )

    updated_agent = upgrade_agent(
        original_agent
    )

    ast.parse(updated_tools)
    ast.parse(updated_agent)

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )

    backup_dir = (
        ROOT.parent
        / "Workout-Agent-upgrade-backups"
        / f"stage15_{timestamp}"
    )

    backup_dir.mkdir(
        parents=True,
        exist_ok=False,
    )

    shutil.copy2(
        TOOLS_PATH,
        backup_dir / "agent_tools.py",
    )

    shutil.copy2(
        AGENT_PATH,
        backup_dir / "ai_agent.py",
    )

    try:

        TOOLS_PATH.write_text(
            updated_tools,
            encoding="utf-8",
        )

        AGENT_PATH.write_text(
            updated_agent,
            encoding="utf-8",
        )

    except Exception:

        shutil.copy2(
            backup_dir / "agent_tools.py",
            TOOLS_PATH,
        )

        shutil.copy2(
            backup_dir / "ai_agent.py",
            AGENT_PATH,
        )

        raise

    print("STAGE 15 INTEGRATION SUCCESS")
    print("Updated: agent_tools.py")
    print("Updated: ai_agent.py")
    print("Backups:", backup_dir)


if __name__ == "__main__":

    main()
    