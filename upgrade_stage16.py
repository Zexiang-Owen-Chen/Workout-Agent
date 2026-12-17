import ast
import shutil

from pathlib import Path
from datetime import datetime


ROOT = Path(__file__).resolve().parent

TOOLS_FILE = ROOT / "agent_tools.py"

POLICY_FILE = ROOT / "agent_policy.py"


def replace_once(text, old, new):

    count = text.count(old)

    if count != 1:

        raise RuntimeError(
            f"Expected exactly one matching block, "
            f"found {count}: {old[:100]}"
        )

    return text.replace(
        old,
        new,
        1,
    )


def upgrade_tools(text):

    if "ANALYTICS_TOOL_MODELS" in text:

        raise RuntimeError(
            "Analytics tools already installed"
        )

    text = replace_once(
        text,
        "import agent_operations\n",
        """import agent_operations

from agent_analytics_tools import (
    ANALYTICS_TOOL_MODELS,
    ANALYTICS_TOOL_DESCRIPTIONS,
    ANALYTICS_TOOL_HANDLERS,
)
""",
    )

    text = replace_once(
        text,
        "TOOLS = [\n",
        """TOOL_MODELS.update(ANALYTICS_TOOL_MODELS)

TOOL_DESCRIPTIONS.update(
    ANALYTICS_TOOL_DESCRIPTIONS
)

TOOLS = [
""",
    )

    text = replace_once(
        text,
        "NO_ARGUMENT_TOOLS = {",
        """TOOL_HANDLERS.update(
    ANALYTICS_TOOL_HANDLERS
)

NO_ARGUMENT_TOOLS = {""",
    )

    return text


def upgrade_policy(text):

    if "ADVANCED_FITNESS_POLICY" in text:

        raise RuntimeError(
            "Advanced policy already installed"
        )

    return (
        text.rstrip()
        + "\n\n"
        + "from advanced_agent_policy import "
          "ADVANCED_FITNESS_POLICY\n\n"
        + "SYSTEM_PROMPT += ADVANCED_FITNESS_POLICY\n"
    )


def main():

    originals = {
        TOOLS_FILE: TOOLS_FILE.read_text(
            encoding="utf-8"
        ),

        POLICY_FILE: POLICY_FILE.read_text(
            encoding="utf-8"
        ),
    }

    upgraded = {
        TOOLS_FILE: upgrade_tools(
            originals[TOOLS_FILE]
        ),

        POLICY_FILE: upgrade_policy(
            originals[POLICY_FILE]
        ),
    }

    for path, content in upgraded.items():

        ast.parse(
            content,
            filename=str(path),
        )

    for name in (
        "agent_analytics_tools.py",
        "advanced_agent_policy.py",
    ):

        path = ROOT / name

        ast.parse(
            path.read_text(encoding="utf-8"),
            filename=str(path),
        )

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S_%f"
    )

    backup = (
        ROOT.parent
        / "Workout-Agent-upgrade-backups"
        / f"stage16_{timestamp}"
    )

    backup.mkdir(
        parents=True,
        exist_ok=False,
    )

    for path in originals:

        shutil.copy2(
            path,
            backup / path.name,
        )

    try:

        for path, content in upgraded.items():

            path.write_text(
                content,
                encoding="utf-8",
            )

    except Exception:

        for path in originals:

            shutil.copy2(
                backup / path.name,
                path,
            )

        raise

    print("STAGE 16 ANALYTICS INTEGRATION SUCCESS")

    print("Updated files:")

    for path in upgraded:

        print(" -", path.name)

    print("Backup:", backup)


if __name__ == "__main__":

    main()