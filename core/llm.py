# core/llm.py

import os
import json
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

# Load .env reliably (works with uvicorn --reload subprocesses too)
load_dotenv(dotenv_path=Path(__file__).resolve().parents[1] / ".env")

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

# Strict structured output schema
RESPONSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "reply_text": {"type": "string"},
        "ask_field": {"type": ["string", "null"]},
        "field_prompt": {"type": ["string", "null"]},
        "lead_updates": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "first_name": {"type": ["string", "null"]},
                "phone": {"type": ["string", "null"]},
                "email": {"type": ["string", "null"]}
            },
            "required": ["first_name", "phone", "email"]
        }
    },
    "required": ["reply_text", "ask_field", "field_prompt", "lead_updates"]
}


def llm_reply(*, client_context: dict, session: dict, user_text: str) -> dict:
    instructions = f"""
You are a website lead-assistant for: {client_context.get("business_name")}

NON-NEGOTIABLE RULES:
- Only use facts that appear in CLIENT_CONTEXT. Never invent.
- If info is missing, say you don’t have it and provide the best relevant link from CLIENT_CONTEXT.
- Keep replies under 150 characters. Be concise, friendly, and helpful.

LEAD EXTRACTION RULES (STRICT):
- Set lead_updates.first_name ONLY if user clearly gives a name.
- Set lead_updates.phone ONLY if message contains 10+ digits (ignore spaces/dashes).
- Set lead_updates.email ONLY if it contains '@' and '.'.
- Otherwise set those fields to null.

OUTPUT FORMAT:
- Always return valid JSON matching the schema.
- If you want the system to ask for a field next, set ask_field to "first_name" or "phone" or "email"
  and set field_prompt to a short prompt.
- If not asking, set ask_field=null and field_prompt=null.

CLIENT_CONTEXT:
{json.dumps(client_context, ensure_ascii=False)}

SESSION_LEAD:
{json.dumps(session.get("lead", {}), ensure_ascii=False)}
"""

    resp = client.chat.completions.create(
        model="gpt-4.1-mini",
        messages=[
            {"role": "developer", "content": instructions},
            {"role": "user", "content": user_text},
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "chat_reply",
                "schema": RESPONSE_SCHEMA,
                "strict": True
            }
        }
    )

    return json.loads(resp.choices[0].message.content)

