# core/llm.py

import os
import json
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

# Load .env reliably (works with uvicorn --reload subprocesses too)
load_dotenv(dotenv_path=Path(__file__).resolve().parents[1] / ".env")
_client = None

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


def _recent_history(session: dict, max_messages: int = 6, max_chars: int = 220) -> list[dict]:
    messages = session.get("messages", [])
    if not isinstance(messages, list):
        return []

    out = []
    for m in messages[-max_messages:]:
        role = str(m.get("role") or "")
        text = str(m.get("text") or "").strip()
        if role not in {"user", "assistant"} or not text:
            continue
        out.append({"role": role, "text": text[:max_chars]})
    return out


def _get_client():
    global _client
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None
    if _client is None:
        _client = OpenAI(api_key=api_key)
    return _client


def _fallback_reply() -> dict:
    return {
        "reply_text": "I can help with pricing, trial, hours, and location. What would you like to know?",
        "ask_field": None,
        "field_prompt": None,
        "lead_updates": {"first_name": None, "phone": None, "email": None},
    }


def llm_reply(*, client_context: dict, session: dict, user_text: str) -> dict:
    client = _get_client()
    if client is None:
        return _fallback_reply()

    instructions = (
        f"You are the lead assistant for {client_context.get('business_name')}. "
        "Rules: use only CLIENT_CONTEXT facts; never invent; "
        "if missing info, say so briefly and share best relevant link; "
        "reply under 150 chars. "
        "Be friendly and concise, answer the user's actual question first. "
        "Do not ask for name/phone/email in casual Q&A. "
        "Ask contact details only when user intent is pricing, trial, booking, or follow-up. "
        "Never ask extra contact fields after required capture is done unless user explicitly requests follow-up. "
        "Use a helpful consultant tone: 1 direct answer + 1 practical next step when relevant. "
        "If user asks for recommendations, ask one short clarifying question only when necessary. "
        "lead_updates rules: first_name only if clear name; phone only if 10+ digits; "
        "email only if contains @ and .; otherwise null. "
        "Return strict JSON schema only. "
        "ask_field must be first_name|phone|email or null; field_prompt null unless asking. "
        f"CLIENT_CONTEXT={json.dumps(client_context, ensure_ascii=False, separators=(',', ':'))} "
        f"SESSION_LEAD={json.dumps(session.get('lead', {}), ensure_ascii=False, separators=(',', ':'))} "
        f"RECENT_HISTORY={json.dumps(_recent_history(session), ensure_ascii=False, separators=(',', ':'))}"
    )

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
