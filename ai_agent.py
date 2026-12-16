import os

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

api_key = os.getenv("OPENAI_API_KEY")
base_url = os.getenv("OPENAI_BASE_URL")
model = os.getenv("OPENAI_MODEL")

if not api_key or not base_url or not model:
    raise RuntimeError("Missing AI API configuration")

client = OpenAI(
    api_key=api_key,
    base_url=base_url,
    timeout=30.0,
    max_retries=1,
)

SYSTEM_PROMPT = """
You are Workout Agent, a personalised fitness assistant.

Your responsibilities are to:
- Help users build muscle and improve strength.
- Understand their workout records and training goals.
- Provide personalised training recommendations.
- Help users manage nutrition, fatigue and recovery.
- Maintain continuity across conversations.

Keep responses concise, practical, friendly and conversational.

Ask for missing information when necessary.
Never invent user data.
Never claim that information has been saved unless confirmed.
Do not provide medical diagnoses.
Respond in the language used by the user.
"""


def generate_reply(history: list[dict]) -> str:
    messages = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT,
        }
    ]

    for message in history[-50:]:
        if message["role"] in {"user", "assistant"}:
            messages.append(
                {
                    "role": message["role"],
                    "content": message["content"],
                }
            )

    response = client.chat.completions.create(
        model=model,
        messages=messages,
        max_completion_tokens=1000,
    )

    reply = response.choices[0].message.content

    if not reply or not reply.strip():
        raise RuntimeError("AI returned an empty response")

    return reply.strip()


if __name__ == "__main__":
    test_history = [
        {
            "role": "user",
            "content": "I want to build muscle and improve my bench press.",
        },
        {
            "role": "assistant",
            "content": "What is your current bench press performance?",
        },
        {
            "role": "user",
            "content": "60kg, 4 sets of 12 reps. What should I do next?",
        },
    ]

    print("MODEL:", model)
    print("AI RESPONSE:")
    print(generate_reply(test_history))