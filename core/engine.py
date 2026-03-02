# core/engine.py

from dataclasses import dataclass
from enum import Enum
from typing import Dict, Any, Optional, List
import json
from pathlib import Path
from datetime import datetime, timezone

from core.schema import validate_client, ClientConfigError
from core.llm import llm_reply
from core.context import build_small_client_context
from core.client_store import get_client_from_db
from core.session_store import get_session_from_db, upsert_session_in_db
from core.lead_delivery import deliver_lead_webhook

DATA_DIR = Path("data")
CLIENTS_DIR = DATA_DIR / "clients"
SESSIONS_DIR = DATA_DIR / "sessions"
LOGS_DIR = Path("logs")


class AnswerMode(str, Enum):
    JSON_ONLY = "json_only"
    VERIFIED = "verified"
    CONVERSATIONAL = "conversational"
    HANDOFF = "handoff"


@dataclass
class Reply:
    text: str
    mode: AnswerMode
    events: List[Dict[str, Any]]


def _load_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Missing file: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


# -------------------------
# Client + Session Handling
# -------------------------

def load_client(tenant_id: str) -> Dict[str, Any]:
    client = get_client_from_db(tenant_id)
    if client is None:
        client = _load_json(CLIENTS_DIR / f"{tenant_id}.json")
    validate_client(client)
    return client


def load_session(tenant_id: str, session_id: str) -> Dict[str, Any]:
    session = get_session_from_db(tenant_id, session_id)
    if session is None:
        # Legacy fallback: load from existing JSON session files if present.
        path = SESSIONS_DIR / tenant_id / f"{session_id}.json"
        if path.exists():
            session = _load_json(path)
        else:
            session = {
                "tenant_id": tenant_id,
                "session_id": session_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "lead": {},
                "lead_capture": {
                    "last_asked": None,
                    "pending_intent": None,
                    "conv_answers_count": 0,
                    "conv_gate_triggered": False,
                },
                "messages": [],
            }

    # Backwards-compatible defaults for older session files
    session.setdefault("lead", {})
    session.setdefault("messages", [])
    session.setdefault("lead_capture", {})
    session["lead_capture"].setdefault("last_asked", None)
    session["lead_capture"].setdefault("pending_intent", None)
    session["lead_capture"].setdefault("conv_answers_count", 0)
    session["lead_capture"].setdefault("conv_gate_triggered", False)
    session["lead_capture"].setdefault("lead_delivery_sent", False)
    session["lead_capture"].setdefault("lead_delivery_attempts", 0)

    return session


def save_session(tenant_id: str, session_id: str, session: Dict[str, Any]) -> None:
    upsert_session_in_db(tenant_id, session_id, session)


def log_event(event: Dict[str, Any]) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    path = LOGS_DIR / f"events_{day}.jsonl"
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")


# -------------------------
# Lead Capture Helpers
# -------------------------

def _required_missing(client: Dict[str, Any], lead: Dict[str, Any]) -> Optional[str]:
    for field in client["lead_capture"]["required_fields"]:
        if not lead.get(field):
            return field
    return None


def _is_frustration_text(user_text: str) -> bool:
    t = user_text.strip().lower()
    phrases = [
        "already told you",
        "just told you",
        "i already told you",
        "i just told you",
        "you asked already",
        "why are you asking",
    ]
    return any(p in t for p in phrases)


def _last_assistant_text(session: Dict[str, Any]) -> str:
    messages = session.get("messages", [])
    if not isinstance(messages, list):
        return ""
    for m in reversed(messages):
        if m.get("role") == "assistant":
            return str(m.get("text") or "")
    return ""


def _field_label(field: str) -> str:
    return {
        "first_name": "first name",
        "phone": "phone number",
        "email": "email",
    }.get(field, field.replace("_", " "))


def _alternate_reask(field: str, fallback: str) -> str:
    variants = {
        "first_name": "To keep going, what first name should I use for you?",
        "phone": "To continue, what is the best phone number to reach you?",
        "email": "To continue, what email should we use?",
    }
    return variants.get(field, fallback)


def _build_field_prompt(
    *,
    client: Dict[str, Any],
    session: Dict[str, Any],
    lead: Dict[str, Any],
    field: str,
    user_text: str,
) -> str:
    prompts = client.get("lead_capture", {}).get("prompts", {})
    base_prompt = prompts.get(field, "Can you share that again?")

    if _is_frustration_text(user_text):
        known_parts: List[str] = []
        if lead.get("first_name"):
            known_parts.append(f"first name ({lead.get('first_name')})")
        if lead.get("phone"):
            p = str(lead.get("phone"))
            masked = ("*" * max(0, len(p) - 4)) + p[-4:] if p else ""
            known_parts.append(f"phone ({masked})")
        if lead.get("email"):
            known_parts.append("email")

        if known_parts:
            known_text = "I already have your " + ", ".join(known_parts) + ". "
        else:
            known_text = ""
        return f"I hear you. {known_text}I still need your {_field_label(field)}."

    last_bot = _last_assistant_text(session).strip().lower()
    if last_bot and last_bot == base_prompt.strip().lower():
        return _alternate_reask(field, base_prompt)

    return base_prompt


def _attempt_lead_delivery(
    *,
    client: Dict[str, Any],
    session: Dict[str, Any],
    tenant_id: str,
    session_id: str,
    lead: Dict[str, Any],
    lead_capture: Dict[str, Any],
    intent: Optional[str],
    ts: str,
    events: List[Dict[str, Any]],
) -> None:
    if lead_capture.get("lead_delivery_sent"):
        return

    attempts = int(lead_capture.get("lead_delivery_attempts", 0))
    max_attempts = int(client.get("lead_delivery", {}).get("max_attempts", 3))
    if attempts >= max_attempts:
        return

    result = deliver_lead_webhook(
        client=client,
        tenant_id=tenant_id,
        session_id=session_id,
        lead=lead,
        intent=intent,
        ts=ts,
    )

    if not result.get("attempted"):
        return

    lead_capture["lead_delivery_attempts"] = attempts + 1
    if result.get("success"):
        lead_capture["lead_delivery_sent"] = True
        lead_capture["lead_delivery_sent_at"] = ts
    else:
        lead_capture["lead_delivery_last_error"] = result.get("error")

    session["lead_capture"] = lead_capture

    event_type = "lead_webhook_delivered" if result.get("success") else "lead_webhook_failed"
    event = {
        "type": event_type,
        "tenant_id": tenant_id,
        "session_id": session_id,
        "ts": ts,
        "attempt": lead_capture["lead_delivery_attempts"],
        "status_code": result.get("status_code"),
        "error": result.get("error"),
    }
    events.append(event)
    log_event(event)


def _extract_field_value(field: str, user_text: str) -> Optional[str]:
    t = user_text.strip()
    if not t:
        return None

    if field == "first_name":
        lowered = t.lower()
        blocked_phrases = {
            "just told you",
            "i just told you",
            "already told you",
            "i already told you",
            "told you",
            "no",
            "nah",
            "n/a",
            "na",
            "none",
            "skip",
        }
        if lowered in blocked_phrases:
            return None

        cleaned = "".join(ch if (ch.isalpha() or ch.isspace()) else " " for ch in t)
        parts = [p for p in cleaned.split() if p]
        if not parts:
            return None

        candidate = parts[0]
        if 2 <= len(candidate) <= 32 and candidate.isalpha():
            return candidate.title()
        return None

    if field == "phone":
        digits = "".join(ch for ch in t if ch.isdigit())
        return digits if len(digits) >= 10 else None

    if field == "email":
        return t if ("@" in t and "." in t) else None

    return t


# -------------------------
# Intent Helpers
# -------------------------

def _handoff_intent(user_text: str) -> Optional[str]:
    t = user_text.lower()
    trial_words = ["trial", "book", "booking", "free trial", "intro"]
    price_words = ["price", "pricing", "cost", "membership", "rates"]

    if any(w in t for w in trial_words):
        return "trial"
    if any(w in t for w in price_words):
        return "pricing"
    return None


# -------------------------
# Routing
# -------------------------

def route_mode(user_text: str) -> AnswerMode:
    if _handoff_intent(user_text) is not None:
        return AnswerMode.HANDOFF

    t = user_text.lower()
    if any(k in t for k in ["hours", "open", "close", "location", "address", "where"]):
        return AnswerMode.JSON_ONLY

    return AnswerMode.CONVERSATIONAL


# -------------------------
# Main Reply Engine
# -------------------------

def reply(tenant_id: str, session_id: str, user_text: str) -> Reply:
    try:
        client = load_client(tenant_id)
    except ClientConfigError as e:
        return Reply(
            text=f"Setup issue: {e}. Please fix the client configuration.",
            mode=AnswerMode.HANDOFF,
            events=[]
        )

    session = load_session(tenant_id, session_id)
    mode = route_mode(user_text)
    now = datetime.now(timezone.utc).isoformat()

    session["messages"].append({"role": "user", "text": user_text, "ts": now})

    lead = session.get("lead", {})
    lead_capture = session.get("lead_capture", {})
    events: List[Dict[str, Any]] = []

    # Store pending intent when user asks a gated question
    incoming_intent = _handoff_intent(user_text)
    if incoming_intent:
        lead_capture["pending_intent"] = incoming_intent
        session["lead_capture"] = lead_capture

    # -------------------------------------------------
    # STICKY LEAD-CAPTURE (always runs first)
    # -------------------------------------------------
    last_asked = lead_capture.get("last_asked")
    if last_asked and not lead.get(last_asked):
        value = _extract_field_value(last_asked, user_text)
        if value:
            lead[last_asked] = value
            session["lead"] = lead
            lead_capture["last_asked"] = None
            session["lead_capture"] = lead_capture

            log_event({
                "type": "lead_field_captured",
                "tenant_id": tenant_id,
                "session_id": session_id,
                "field": last_asked,
                "ts": now
            })

            # After capturing, continue gating flow if needed
            mode = AnswerMode.HANDOFF
        else:
            # Invalid value -> re-ask same field
            bot_text = _build_field_prompt(
                client=client,
                session=session,
                lead=lead,
                field=last_asked,
                user_text=user_text,
            )
            session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
            save_session(tenant_id, session_id, session)
            return Reply(text=bot_text, mode=AnswerMode.HANDOFF, events=events)

    # -----------------------------------
    # HANDOFF (pricing/trial/booking gated)
    # -----------------------------------
    if mode == AnswerMode.HANDOFF:
        intent = lead_capture.get("pending_intent") or "pricing"

        missing = _required_missing(client, lead)
        if missing:
            bot_text = _build_field_prompt(
                client=client,
                session=session,
                lead=lead,
                field=missing,
                user_text=user_text,
            )
            lead_capture["last_asked"] = missing
            session["lead_capture"] = lead_capture
            session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
            save_session(tenant_id, session_id, session)
            return Reply(text=bot_text, mode=AnswerMode.HANDOFF, events=events)

        _attempt_lead_delivery(
            client=client,
            session=session,
            tenant_id=tenant_id,
            session_id=session_id,
            lead=lead,
            lead_capture=lead_capture,
            intent=intent,
            ts=now,
            events=events,
        )

        # Lead complete -> respond based on intent
        if intent == "trial":
            trial_link = (
                client.get("v1_intent_links", {}).get("trial")
                or client.get("cta", {}).get("link")
                or client.get("website")
            )
            bot_text = f"Sure — book a free trial here: {trial_link}"
            bot_mode = AnswerMode.JSON_ONLY
        else:
            pricing_policy = client["pricing_policy"]
            summary_lines = [
                f"- {x['label']}: {x['amount_display']}"
                for x in pricing_policy.get("summary", [])
            ]
            bot_text = (
                f"{pricing_policy.get('disclaimer', '')}\n"
                + "\n".join(summary_lines)
                + f"\n\nView full details: {pricing_policy['link']}"
            )
            bot_mode = AnswerMode.JSON_ONLY

        # Clear pending intent after serving
        lead_capture["pending_intent"] = None
        session["lead_capture"] = lead_capture

        session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
        save_session(tenant_id, session_id, session)
        return Reply(text=bot_text, mode=bot_mode, events=events)

    # -------------------------
    # JSON_ONLY (hours/location)
    # -------------------------
    if mode == AnswerMode.JSON_ONLY:
        t = user_text.lower()
        parts: List[str] = []

        if any(k in t for k in ["hour", "open", "close"]):
            hours = client["hours"]
            parts.append(f"Hours: {hours.get('staffed_hours')}")
            parts.append(f"Schedule: {hours.get('link')}")

        if any(k in t for k in ["location", "address", "where"]):
            parts.append(client["address"]["primary"])
            contact = client.get("v1_intent_links", {}).get("location")
            if contact:
                parts.append(f"Directions: {contact}")

        bot_text = " ".join(parts) if parts else "How can I help?"
        session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
        save_session(tenant_id, session_id, session)
        return Reply(text=bot_text, mode=AnswerMode.JSON_ONLY, events=events)

    # -------------------------
    # CONVERSATIONAL (LLM)
    #  - Answer first question
    #  - On second question, interject and ask for name/phone
    # -------------------------
    conv_count = int(lead_capture.get("conv_answers_count", 0))
    conv_gate_triggered = bool(lead_capture.get("conv_gate_triggered", False))
    missing = _required_missing(client, lead)

    # If they've already gotten 1 conversational answer, and still missing lead fields:
    if (conv_count >= 1) and missing and (not conv_gate_triggered) and (lead_capture.get("last_asked") is None):
        bot_text = _build_field_prompt(
            client=client,
            session=session,
            lead=lead,
            field=missing,
            user_text=user_text,
        )
        lead_capture["last_asked"] = missing
        lead_capture["conv_gate_triggered"] = True
        session["lead_capture"] = lead_capture

        session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
        save_session(tenant_id, session_id, session)
        return Reply(text=bot_text, mode=AnswerMode.HANDOFF, events=events)

    # Otherwise answer normally with LLM
    try:
        small_context = build_small_client_context(client)
        result = llm_reply(client_context=small_context, session=session, user_text=user_text)
        bot_text = result.get("reply_text") or "How can I help?"
    except Exception:
        bot_text = "Sorry — I’m having trouble right now. Try again?"

    # Count only actual conversational answers
    lead_capture["conv_answers_count"] = conv_count + 1
    session["lead_capture"] = lead_capture

    session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
    save_session(tenant_id, session_id, session)
    return Reply(text=bot_text, mode=AnswerMode.CONVERSATIONAL, events=events)
