import ast
import shutil

from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parent

BACKUP = ROOT.parent / (
    "workout_stage18_final_backup_"
    + datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )
)

path = ROOT / "proactive_agent.py"

content = path.read_text(
    encoding="utf-8-sig"
)


def replace_once(old, new):

    global content

    if content.count(old) != 1:

        raise RuntimeError(
            "Unexpected source structure: "
            + old[:100]
        )

    content = content.replace(
        old,
        new,
        1,
    )


replace_once(
    "import database",

    """import database

from proactive_science import (
    PROACTIVE_SCIENCE_TOOL,
    PROACTIVE_SCIENCE_POLICY,
    execute_proactive_search,
)""",
)


start = content.index(
    "        response = client.chat.completions.create("
)

end = content.index(
    "        if not response.choices:",
    start,
)


content = (
    content[:start]

    + '''        messages = [
            {
                "role": "system",

                "content": (
                    PROACTIVE_SYSTEM_PROMPT
                    + PROACTIVE_SCIENCE_POLICY
                ),
            },

            {
                "role": "user",

                "content": serialise_context(
                    context
                ),
            },
        ]

        response = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=[PROACTIVE_SCIENCE_TOOL],
            tool_choice="auto",
            max_completion_tokens=1000,
        )

        if not response.choices:

            raise RuntimeError(
                "Missing proactive model response"
            )

        initial_message = response.choices[0].message

        calls = getattr(
            initial_message,
            "tool_calls",
            None,
        ) or []

        if calls:

            if len(calls) != 1:

                return no_contact(
                    "Proactive scientific search limit exceeded"
                )

            call = calls[0]

            if (
                call.type != "function"
                or call.function.name
                    != "search_proactive_science"
                or not isinstance(call.id, str)
                or not call.id.strip()
                or len(call.id) > 255
            ):

                return no_contact(
                    "Invalid proactive scientific tool call"
                )

            evidence = execute_proactive_search(
                call.function.arguments
            )

            messages.append({
                "role": "assistant",

                "content": initial_message.content,

                "tool_calls": [
                    {
                        "id": call.id,

                        "type": "function",

                        "function": {
                            "name": call.function.name,

                            "arguments":
                                call.function.arguments,
                        },
                    }
                ],
            })

            messages.append({
                "role": "tool",

                "tool_call_id": call.id,

                "content": json.dumps(
                    evidence,
                    ensure_ascii=False,
                    allow_nan=False,
                ),
            })

            messages.append({
                "role": "system",

                "content": (
                    "Scientific search budget exhausted. "
                    "Return the required proactive decision "
                    "JSON object. Do not request more tools."
                ),
            })

            response = client.chat.completions.create(
                model=model,
                messages=messages,
                max_completion_tokens=1000,
            )

            if not response.choices:

                raise RuntimeError(
                    "Missing final proactive response"
                )

            if getattr(
                response.choices[0].message,
                "tool_calls",
                None,
            ):

                return no_contact(
                    "Additional scientific search rejected"
                )

'''

    + content[end:]
)


ast.parse(
    content,
    filename=str(path),
)


BACKUP.mkdir(
    parents=True,
    exist_ok=False,
)

shutil.copy2(
    path,
    BACKUP / path.name,
)


try:

    path.write_text(
        content,
        encoding="utf-8",
    )

except Exception:

    shutil.copy2(
        BACKUP / path.name,
        path,
    )

    raise


print("UPDATED:", path.name)

print("STAGE 18 FINAL UPGRADE SUCCESS")

print("Backup:", BACKUP)

print("Production database not modified")