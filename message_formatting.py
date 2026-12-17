import re


def format_message(text: str) -> str:

    if not isinstance(text, str):
        raise TypeError("Message must be a string")

    text = text.replace("\r\n", "\n").replace("\r", "\n")

    text = re.sub(
        r"(?m)^[ \t]{0,3}#{1,6}[ \t]+",
        "",
        text,
    )

    text = re.sub(
        r"\*\*([^\n]+?)\*\*",
        r"\1",
        text,
    )

    text = re.sub(
        r"(?<!\w)__([^\n]+?)__(?!\w)",
        r"\1",
        text,
    )

    text = re.sub(
        r"(?m)^[ \t]*[-*_]{3,}[ \t]*$",
        "",
        text,
    )

    text = re.sub(
        r"(?m)^([ \t]*)[-*+\u2022\u25cf\u25aa][ \t]+",
        r"\1- ",
        text,
    )

    text = re.sub(
        r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)",
        r"\1 (\2)",
        text,
    )

    text = re.sub(
        r"\n{3,}",
        "\n\n",
        text,
    )

    return text.strip()
