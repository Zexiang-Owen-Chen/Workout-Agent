import ast
import shutil

from pathlib import Path
from datetime import datetime


ROOT = Path(__file__).resolve().parent

TOOLS_FILE = ROOT / "agent_tools.py"

TEST_FILE = ROOT / "tests" / "test_agent_tools.py"

POLICY_FILE = ROOT / "advanced_agent_policy.py"


def replace_once(text, old, new):

    count = text.count(old)

    if count != 1:

        raise RuntimeError(
            f"Expected one matching block, "
            f"found {count}: {old[:100]}"
        )

    return text.replace(old, new, 1)


def upgrade_tools(text):

    if "GOAL_TOOL_MODELS" in text:

        raise RuntimeError(
            "Goal tools already installed"
        )

    text = replace_once(
        text,
        "import agent_operations\n",
        """import agent_operations

from agent_goal_tools import (
    GOAL_TOOL_MODELS,
    GOAL_TOOL_DESCRIPTIONS,
    GOAL_TOOL_HANDLERS,
    GOAL_WRITE_TOOLS,
)
""",
    )

    text = replace_once(
        text,
        "TOOLS = [\n",
        """TOOL_MODELS.update(GOAL_TOOL_MODELS)

TOOL_DESCRIPTIONS.update(
    GOAL_TOOL_DESCRIPTIONS
)

WRITE_TOOLS.update(GOAL_WRITE_TOOLS)

TOOLS = [
""",
    )

    text = replace_once(
        text,
        "NO_ARGUMENT_TOOLS = {",
        """TOOL_HANDLERS.update(
    GOAL_TOOL_HANDLERS
)

NO_ARGUMENT_TOOLS = {""",
    )

    text = replace_once(
        text,
        '"Update confirmed personal information or fitness goals. "',
        '"Update confirmed personal profile information. "',
    )

    text = replace_once(
        text,
        '"Do not silently replace existing fitness goals."',
        '"Use dedicated goal tools for fitness goal changes."',
    )

    text = replace_once(
        text,
        """    if name in MEAL_TOOLS:

        forbidden_fields.add("logged_at")
""",
        """    if name in MEAL_TOOLS:

        forbidden_fields.add("logged_at")

    if name == "update_profile":

        forbidden_fields.add("goal")
""",
    )

    text = replace_once(
        text,
        """        reject_reserved_fields(
            data,
            forbidden_fields,
        )
""",
        """        if (
            name == "update_profile"
            and context.tool_call_id is not None
        ):

            forbidden_fields.add("goal")

        reject_reserved_fields(
            data,
            forbidden_fields,
        )
""",
    )

    return text


def upgrade_tests(text):

    text = replace_once(
        text,
        '    "query_memories",\n}',
        '''    "query_memories",
    "query_goals",
    "get_training_analysis",
    "get_nutrition_analysis",
    "get_recovery_analysis",
    "get_integrated_analysis",
}''',
    )

    text = replace_once(
        text,
        '    "retract_memory",\n}',
        '''    "retract_memory",
    "create_goal",
    "revise_goal",
}''',
    )

    return text


def upgrade_policy(text):

    return replace_once(
        text,
        """A recommendation is not itself authorisation to change
the user's stored goals.""",
        """A recommendation is not itself authorisation to change
the user's stored goals.

Use query_goals, create_goal and revise_goal for
structured fitness goal management.

Do not use update_profile to modify fitness goals.

A legacy profile goal is historical information until
the user confirms its continued relevance.

Do not store a second copy of a structured goal as
a long-term memory merely to duplicate the same fact.

Never mark a goal achieved solely because an estimated
metric appears to reach its target. Discuss the evidence
and confirm the intended status change with the user.""",
    )


def main():

    originals = {
        path: path.read_text(encoding="utf-8")
        for path in (
            TOOLS_FILE,
            TEST_FILE,
            POLICY_FILE,
        )
    }

    upgraded = {
        TOOLS_FILE: upgrade_tools(
            originals[TOOLS_FILE]
        ),

        TEST_FILE: upgrade_tests(
            originals[TEST_FILE]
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

    goal_tools = ROOT / "agent_goal_tools.py"

    ast.parse(
        goal_tools.read_text(encoding="utf-8"),
        filename=str(goal_tools),
    )

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S_%f"
    )

    backup = (
        ROOT.parent
        / "Workout-Agent-upgrade-backups"
        / f"stage16_goals_{timestamp}"
    )

    backup.mkdir(
        parents=True,
        exist_ok=False,
    )

    for path in originals:

        destination = backup / path.relative_to(ROOT)

        destination.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        shutil.copy2(
            path,
            destination,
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
                backup / path.relative_to(ROOT),
                path,
            )

        raise

    print("STAGE 16 GOAL INTEGRATION SUCCESS")

    print("Backup:", backup)

    for path in upgraded:

        print("Updated:", path.relative_to(ROOT))


if __name__ == "__main__":

    main()