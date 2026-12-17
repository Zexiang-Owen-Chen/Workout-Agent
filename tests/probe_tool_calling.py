import os

from dotenv import load_dotenv
from openai import OpenAI


load_dotenv()

client = OpenAI(
    api_key=os.environ["OPENAI_API_KEY"],
    base_url=os.environ["OPENAI_BASE_URL"],
    timeout=30,
    max_retries=0
)

model = os.environ["OPENAI_MODEL"]

tools = [
    {
        "type": "function",
        "function": {
            "name": "get_training_record",
            "description": "Retrieve a previous training record.",
            "parameters": {
                "type": "object",
                "properties": {
                    "exercise": {
                        "type": "string"
                    }
                },
                "required": ["exercise"],
                "additionalProperties": False
            }
        }
    }
]

messages = [
    {
        "role": "system",
        "content": (
            "Use the available tool to retrieve training records. "
            "Never invent training data."
        )
    },
    {
        "role": "user",
        "content": "What was my last bench press performance?"
    }
]

response = client.chat.completions.create(
    model=model,
    messages=messages,
    tools=tools,
    tool_choice="auto"
)

message = response.choices[0].message

assert message.tool_calls, "No tool call returned"

print("MODEL:", model)
print("TOOL CALLING: SUPPORTED")

messages.append(message.model_dump(exclude_none=True))

for call in message.tool_calls:

    print("TOOL:", call.function.name)
    print("ARGUMENTS:", call.function.arguments)

    assert call.function.name == "get_training_record"

    messages.append({
        "role": "tool",
        "tool_call_id": call.id,
        "content": (
            '{"exercise":"bench press",'
            '"weight_kg":60,"sets":4,"reps_per_set":12}'
        )
    })

final_response = client.chat.completions.create(
    model=model,
    messages=messages,
    tools=tools,
    tool_choice="none"
)

reply = final_response.choices[0].message.content

assert reply, "No final response returned"

print("FINAL REPLY:", reply)
print("TOOL CALLING ROUND TRIP: SUCCESS")