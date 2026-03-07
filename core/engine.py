# core/engine.py

from dataclasses import dataclass
from enum import Enum
from typing import Dict, Any, Optional, List
import hashlib
import json
import re
from difflib import get_close_matches
from pathlib import Path
from datetime import datetime, timezone

from core.schema import validate_client, ClientConfigError
from core.llm import llm_reply
from core.context import build_small_client_context
from core.client_store import get_client_from_db
from core.session_store import get_session_from_db, upsert_session_in_db
from core.lead_delivery import deliver_lead_webhook
from core.alerts import send_lead_webhook_failure_alert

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
    session["lead_capture"].setdefault("playbook_followups_asked", [])
    session["lead_capture"].setdefault("playbook_followup_variants", {})
    session["lead_capture"].setdefault("playbook_variant_conversion_logged", [])
    session["lead_capture"].setdefault("class_reco_pending", False)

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


def _is_greeting_text(user_text: str) -> bool:
    t = user_text.strip().lower()
    return t in {"hi", "hii", "hey", "hello", "helo", "hlo", "yo", "sup", "hu"}


def _is_phone_refusal_text(user_text: str) -> bool:
    t = user_text.strip().lower()
    phrases = [
        "dont want",
        "don't want",
        "do not want",
        "not comfortable",
        "no phone",
        "without phone",
        "i don't want to give",
        "i dont want to give",
        "prefer not",
    ]
    return any(p in t for p in phrases)


def _normalize_user_text(user_text: str) -> str:
    text = (user_text or "").strip()
    if not text:
        return ""

    alias_map = {
        "hu": "hi",
        "helo": "hello",
        "hlo": "hello",
        "pritcing": "pricing",
        "prcing": "pricing",
        "pricng": "pricing",
        "trail": "trial",
        "bok": "book",
        "bokking": "booking",
        "locaton": "location",
        "adress": "address",
    }
    vocab = [
        "hi", "hello", "pricing", "price", "cost", "membership", "trial",
        "book", "booking", "hours", "open", "close", "location", "address",
        "where", "class", "recommend",
    ]

    tokens = re.findall(r"\w+|\W+", text.lower())
    out: list[str] = []
    for tok in tokens:
        if not tok.isalpha():
            out.append(tok)
            continue
        if tok in alias_map:
            out.append(alias_map[tok])
            continue
        close = get_close_matches(tok, vocab, n=1, cutoff=0.88)
        out.append(close[0] if close else tok)
    return "".join(out)


def _intent_with_confidence(user_text: str) -> tuple[Optional[str], float]:
    t = user_text.lower()
    trial_words = ["trial", "book", "booking", "free trial", "intro"]
    price_words = ["price", "pricing", "cost", "membership", "rates"]

    trial_hits = sum(1 for w in trial_words if w in t)
    price_hits = sum(1 for w in price_words if w in t)

    if trial_hits > 0 and price_hits == 0:
        return "trial", 0.95 if trial_hits >= 2 else 0.8
    if price_hits > 0 and trial_hits == 0:
        return "pricing", 0.95 if price_hits >= 2 else 0.8
    if trial_hits > 0 and price_hits > 0:
        return None, 0.35
    return None, 0.0


def _clarify_intent_one_liner() -> str:
    return "Quick check: do you want pricing info, trial booking, or class schedule?"


def _phone_refusal_reply(client: Dict[str, Any]) -> str:
    links = client.get("v1_intent_links", {})
    pricing = links.get("pricing") if isinstance(links, dict) else None
    trial = links.get("trial") if isinstance(links, dict) else None
    schedule = _schedule_link(client)

    parts = ["No problem. You can continue without sharing your phone."]
    if pricing:
        parts.append(f"Pricing details: {pricing}")
    if trial:
        parts.append(f"Trial booking: {trial}")
    if schedule:
        parts.append(f"Class schedule: {schedule}")
    parts.append("If you'd like personalized help later, share your phone anytime.")
    return " ".join(parts)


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
        "first_name": "Thanks. What first name should I use for you?",
        "phone": "Thanks. What's the best phone number to reach you?",
        "email": "Thanks. What's the best email to use?",
    }
    return variants.get(field, fallback)


def _build_field_prompt(
    *,
    client: Dict[str, Any],
    session: Dict[str, Any],
    lead: Dict[str, Any],
    field: str,
    user_text: str,
    intent: Optional[str] = None,
) -> str:
    prompts = client.get("lead_capture", {}).get("prompts", {})
    base_prompt = prompts.get(field, "Can you share that again?")
    prompt_text = base_prompt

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
        prompt_text = f"I hear you. {known_text}To help properly, I still need your {_field_label(field)}."
        return prompt_text

    # Conversion-friendly prompts: share value first, then request details.
    if intent == "pricing":
        summary = client.get("pricing_policy", {}).get("summary", [])
        teaser = ""
        if isinstance(summary, list) and summary:
            top = summary[0]
            if isinstance(top, dict):
                label = str(top.get("label") or "").strip()
                amount = str(top.get("amount_display") or "").strip()
                if label or amount:
                    teaser = f"We have options like {label}: {amount}. "
        if field == "first_name":
            prompt_text = f"{teaser}I can help you choose the right option. What's your first name?"
        elif field == "phone":
            prompt_text = f"{teaser}So I can recommend the best fit, what's your phone number?"

    if intent == "trial":
        trial_link = (
            client.get("v1_intent_links", {}).get("trial")
            or client.get("cta", {}).get("link")
            or client.get("website")
        )
        if field == "first_name":
            prompt_text = "Great, I can help you start a trial. What's your first name?"
        elif field == "phone":
            prompt_text = "Perfect. What's the best phone number for booking your intro slot?"
        elif field == "email":
            prompt_text = "If you want, I can also send details by email. What's the best email?"
        elif trial_link:
            prompt_text = f"You can also check trial details here: {trial_link}"

    last_bot = _last_assistant_text(session).strip().lower()
    if last_bot and last_bot == prompt_text.strip().lower():
        return _alternate_reask(field, prompt_text)

    return prompt_text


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

    if not result.get("success"):
        alert_result = send_lead_webhook_failure_alert(
            tenant_id=tenant_id,
            session_id=session_id,
            attempt=lead_capture["lead_delivery_attempts"],
            status_code=result.get("status_code"),
            error=result.get("error"),
            ts=ts,
        )
        alert_event_type = "lead_webhook_alert_skipped"
        if alert_result.get("attempted") and alert_result.get("success"):
            alert_event_type = "lead_webhook_alert_sent"
        elif alert_result.get("attempted") and not alert_result.get("success"):
            alert_event_type = "lead_webhook_alert_failed"

        lead_capture["lead_alert_status"] = alert_event_type.replace("lead_webhook_alert_", "")
        lead_capture["lead_alert_ts"] = ts
        lead_capture["lead_alert_error"] = alert_result.get("error")
        lead_capture["lead_alert_reason"] = alert_result.get("reason")
        session["lead_capture"] = lead_capture

        alert_event = {
            "type": alert_event_type,
            "tenant_id": tenant_id,
            "session_id": session_id,
            "ts": ts,
            "attempt": lead_capture["lead_delivery_attempts"],
            "error": alert_result.get("error"),
            "reason": alert_result.get("reason"),
        }
        events.append(alert_event)
        log_event(alert_event)


def _intent_followup(
    *,
    client: Dict[str, Any],
    intent: str,
    session_id: str,
    lead_capture: Dict[str, Any],
) -> tuple[str, Optional[str]]:
    asked = lead_capture.get("playbook_followups_asked", [])
    if not isinstance(asked, list):
        asked = []
    if intent in asked:
        return "", None

    msg_lib = client.get("assistant_policy", {}).get("message_library", {})
    ab_test = client.get("assistant_policy", {}).get("ab_test", {})
    industry = str(client.get("industry") or "").strip().lower()

    trial_candidates = []
    pricing_candidates = []
    if isinstance(msg_lib, dict):
        raw_trial = msg_lib.get("playbook_followup_trial_variants", [])
        raw_pricing = msg_lib.get("playbook_followup_pricing_variants", [])
        if isinstance(raw_trial, list):
            trial_candidates = [x for x in raw_trial if isinstance(x, str) and x.strip()]
        if isinstance(raw_pricing, list):
            pricing_candidates = [x for x in raw_pricing if isinstance(x, str) and x.strip()]

    if not trial_candidates or not pricing_candidates:
        if industry in {"fitness", "health_fitness", "health and fitness", "gym"}:
            default_trial = "Want help picking your first class time?"
            default_pricing = "Want help choosing unlimited vs class-pack?"
        else:
            default_trial = "Want help choosing the best time to get started?"
            default_pricing = "Want help choosing the best plan for your goals?"

        if not trial_candidates:
            trial_candidates = [default_trial]
        if not pricing_candidates:
            pricing_candidates = [default_pricing]

    def _variant_candidates(value: Any) -> Dict[str, str]:
        if isinstance(value, dict):
            out = {}
            for k in ("A", "B"):
                v = value.get(k)
                if isinstance(v, str) and v.strip():
                    out[k] = v.strip()
            return out
        if isinstance(value, list):
            cleaned = [x.strip() for x in value if isinstance(x, str) and x.strip()]
            if len(cleaned) >= 2:
                return {"A": cleaned[0], "B": cleaned[1]}
        return {}

    ab_key = "playbook_followup_trial_variants" if intent == "trial" else "playbook_followup_pricing_variants"
    ab_candidates = _variant_candidates(ab_test.get(ab_key) if isinstance(ab_test, dict) else None)

    variant: Optional[str] = None
    if ab_candidates.get("A") and ab_candidates.get("B"):
        digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
        variant = "A" if (int(digest[:8], 16) % 2 == 0) else "B"
        followup = ab_candidates[variant]
    else:
        followup = trial_candidates[0] if intent == "trial" else pricing_candidates[0]
        variant = "default"

    asked.append(intent)
    lead_capture["playbook_followups_asked"] = asked
    variants = lead_capture.get("playbook_followup_variants", {})
    if not isinstance(variants, dict):
        variants = {}
    variants[intent] = variant
    lead_capture["playbook_followup_variants"] = variants
    return followup, variant


def _extract_field_value(field: str, user_text: str) -> Optional[str]:
    t = user_text.strip()
    if not t:
        return None

    if field == "first_name":
        if _is_greeting_text(t):
            return None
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
        blocked_words = {
            "price", "pricing", "cost", "membership", "rates",
            "trial", "book", "booking", "intro",
            "hours", "hour", "open", "close", "schedule",
            "location", "address", "where",
            "help", "hello", "hi", "hey", "thanks", "thank",
            "can", "could", "would", "should", "please",
            "yes", "yeah", "yep", "no", "nope",
            "recommend", "recommendation", "class", "gym",
            "strength", "fat", "loss", "general", "fitness",
        }
        if candidate.lower() in blocked_words:
            return None

        if 2 <= len(candidate) <= 32 and candidate.isalpha():
            return candidate.title()
        return None

    if field == "phone":
        digits = "".join(ch for ch in t if ch.isdigit())
        return digits if len(digits) >= 10 else None

    if field == "email":
        return t if ("@" in t and "." in t) else None

    return t


def _extract_possible_lead_updates(user_text: str) -> Dict[str, str]:
    updates: Dict[str, str] = {}

    first_name = _extract_field_value("first_name", user_text)
    if first_name:
        updates["first_name"] = first_name

    phone = _extract_field_value("phone", user_text)
    if phone:
        updates["phone"] = phone

    email = _extract_field_value("email", user_text)
    if email:
        updates["email"] = email

    return updates


def _is_class_recommendation_intent(user_text: str) -> bool:
    t = user_text.strip().lower()
    keywords = [
        "recommend",
        "recommendation",
        "which class",
        "what class",
        "best class",
        "class should i",
        "help me choose",
    ]
    return any(k in t for k in keywords)


def _extract_goal_bucket(user_text: str) -> Optional[str]:
    t = user_text.strip().lower()
    if any(k in t for k in ["strength", "muscle", "power", "performance"]):
        return "strength"
    if any(k in t for k in ["fat", "weight", "lose", "lean", "cardio"]):
        return "fat_loss"
    if any(k in t for k in ["beginner", "new", "start", "first time", "general", "fitness"]):
        return "general"
    return None


def _schedule_link(client: Dict[str, Any]) -> str:
    links = client.get("v1_intent_links", {})
    if isinstance(links, dict) and isinstance(links.get("schedule"), str) and links.get("schedule").strip():
        return links.get("schedule").strip()
    hours = client.get("hours", {})
    if isinstance(hours, dict) and isinstance(hours.get("link"), str) and hours.get("link").strip():
        return hours.get("link").strip()
    return str(client.get("website") or "").strip()


def _configured_class_recommendation(client: Dict[str, Any], goal: str) -> Optional[str]:
    policy = client.get("assistant_policy", {})
    if not isinstance(policy, dict):
        return None
    recs = policy.get("class_recommendations", {})
    if not isinstance(recs, dict):
        return None

    val = recs.get(goal)
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


def _class_recommendation_text(client: Dict[str, Any], goal: str) -> str:
    schedule = _schedule_link(client)
    configured = _configured_class_recommendation(client, goal)
    if configured:
        if "http://" in configured or "https://" in configured:
            return configured
        return f"{configured} See times here: {schedule}"

    return ""


def _callback_handoff_intro() -> str:
    return "Great question. I don't want to guess the best class without coach guidance."


def _callback_handoff_done(client: Dict[str, Any], lead: Dict[str, Any]) -> str:
    schedule = _schedule_link(client)
    first_name = str(lead.get("first_name") or "").strip()
    if first_name:
        return (
            f"Thanks {first_name}. Our coaching team will call you shortly to recommend the best class. "
            f"You can also view current times here: {schedule}"
        )
    return (
        "Thanks. Our coaching team will call you shortly to recommend the best class. "
        f"You can also view current times here: {schedule}"
    )


# -------------------------
# Intent Helpers
# -------------------------

def _handoff_intent(user_text: str) -> Optional[str]:
    intent, confidence = _intent_with_confidence(user_text)
    if confidence >= 0.7:
        return intent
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
    normalized_text = _normalize_user_text(user_text)
    mode = route_mode(normalized_text)
    now = datetime.now(timezone.utc).isoformat()

    session["messages"].append({"role": "user", "text": user_text, "ts": now})

    lead = session.get("lead", {})
    lead_capture = session.get("lead_capture", {})
    events: List[Dict[str, Any]] = []

    # Opportunistically capture lead fields from any user message to reduce turns.
    updates = _extract_possible_lead_updates(normalized_text)
    for field, value in updates.items():
        if not lead.get(field):
            lead[field] = value
            log_event({
                "type": "lead_field_captured",
                "tenant_id": tenant_id,
                "session_id": session_id,
                "field": field,
                "ts": now
            })
    session["lead"] = lead

    # If we were waiting on a specific field and this message satisfied it, continue in handoff flow.
    waiting_field = lead_capture.get("last_asked")
    if waiting_field and lead.get(waiting_field):
        lead_capture["last_asked"] = None
        session["lead_capture"] = lead_capture
        mode = AnswerMode.HANDOFF

    # Store pending intent when user asks a gated question
    incoming_intent, intent_conf = _intent_with_confidence(normalized_text)
    if incoming_intent is not None and intent_conf < 0.7:
        incoming_intent = None

    if incoming_intent:
        lead_capture["pending_intent"] = incoming_intent
        session["lead_capture"] = lead_capture

    if incoming_intent is None and intent_conf > 0:
        bot_text = _clarify_intent_one_liner()
        session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
        event = {
            "type": "ambiguous_intent_detected",
            "tenant_id": tenant_id,
            "session_id": session_id,
            "raw_user_text": user_text,
            "normalized_user_text": normalized_text,
            "ts": now,
        }
        events.append(event)
        log_event(event)
        save_session(tenant_id, session_id, session)
        return Reply(text=bot_text, mode=AnswerMode.CONVERSATIONAL, events=events)

    # -----------------------------------
    # Mini-flow: class recommendation
    # Ask one goal question, then recommend + schedule link
    # -----------------------------------
    if lead_capture.get("class_reco_pending") and not lead_capture.get("last_asked"):
        goal = _extract_goal_bucket(normalized_text)
        if goal is None:
            bot_text = "Got it. Is your main goal strength, fat loss, or general fitness?"
            session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
            save_session(tenant_id, session_id, session)
            return Reply(text=bot_text, mode=AnswerMode.CONVERSATIONAL, events=events)

        configured = _configured_class_recommendation(client, goal)
        if configured:
            lead_capture["class_reco_pending"] = False
            session["lead_capture"] = lead_capture
            bot_text = _class_recommendation_text(client, goal)
            session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
            save_session(tenant_id, session_id, session)
            return Reply(text=bot_text, mode=AnswerMode.CONVERSATIONAL, events=events)

        missing = _required_missing(client, lead)
        if missing:
            intro = _callback_handoff_intro()
            prompt = _build_field_prompt(
                client=client,
                session=session,
                lead=lead,
                field=missing,
                user_text=normalized_text,
                intent="trial",
            )
            bot_text = f"{intro} {prompt}"
            lead_capture["class_reco_pending"] = False
            lead_capture["pending_intent"] = "callback_recommendation"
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
            intent="recommendation",
            ts=now,
            events=events,
        )
        lead_capture["class_reco_pending"] = False
        session["lead_capture"] = lead_capture
        bot_text = _callback_handoff_done(client, lead)
        session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
        save_session(tenant_id, session_id, session)
        return Reply(text=bot_text, mode=AnswerMode.HANDOFF, events=events)

    if (
        _is_class_recommendation_intent(normalized_text)
        and not incoming_intent
        and not lead_capture.get("last_asked")
    ):
        lead_capture["class_reco_pending"] = True
        session["lead_capture"] = lead_capture
        bot_text = "Happy to help. What's your main goal right now: strength, fat loss, or general fitness?"
        session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
        save_session(tenant_id, session_id, session)
        return Reply(text=bot_text, mode=AnswerMode.CONVERSATIONAL, events=events)

    # -------------------------------------------------
    # STICKY LEAD-CAPTURE (always runs first)
    # -------------------------------------------------
    last_asked = lead_capture.get("last_asked")
    if last_asked and not lead.get(last_asked):
        # If user shifts to class recommendation, pivot instead of forcing phone/name loop.
        if _is_class_recommendation_intent(normalized_text):
            lead_capture["last_asked"] = None
            lead_capture["pending_intent"] = None
            lead_capture["class_reco_pending"] = True
            session["lead_capture"] = lead_capture
            bot_text = "Happy to help. What's your main goal right now: strength, fat loss, or general fitness?"
            session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
            save_session(tenant_id, session_id, session)
            return Reply(text=bot_text, mode=AnswerMode.CONVERSATIONAL, events=events)

        if _is_phone_refusal_text(normalized_text):
            bot_text = _phone_refusal_reply(client)
            lead_capture["last_asked"] = None
            session["lead_capture"] = lead_capture
            session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
            save_session(tenant_id, session_id, session)
            return Reply(text=bot_text, mode=AnswerMode.CONVERSATIONAL, events=events)

        value = _extract_field_value(last_asked, normalized_text)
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
            if last_asked == "phone" and _is_phone_refusal_text(normalized_text):
                bot_text = _phone_refusal_reply(client)
                lead_capture["last_asked"] = None
                lead_capture["pending_intent"] = None
                session["lead_capture"] = lead_capture
                session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
                save_session(tenant_id, session_id, session)
                return Reply(text=bot_text, mode=AnswerMode.CONVERSATIONAL, events=events)

            # Invalid value -> re-ask same field
            bot_text = _build_field_prompt(
                client=client,
                session=session,
                lead=lead,
                field=last_asked,
                user_text=normalized_text,
                intent=lead_capture.get("pending_intent"),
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
                user_text=normalized_text,
                intent=intent,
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
        if intent == "callback_recommendation":
            bot_text = _callback_handoff_done(client, lead)
            bot_mode = AnswerMode.HANDOFF
        elif intent == "trial":
            trial_link = (
                client.get("v1_intent_links", {}).get("trial")
                or client.get("cta", {}).get("link")
                or client.get("website")
            )
            bot_text = f"Great choice. You can book a free trial here: {trial_link}"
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

        if intent in {"trial", "pricing"}:
            followup, variant = _intent_followup(
                client=client,
                intent=intent,
                session_id=session_id,
                lead_capture=lead_capture,
            )
            if followup:
                bot_text = f"{bot_text}\n\n{followup}"
                shown_event = {
                    "type": "followup_variant_shown",
                    "tenant_id": tenant_id,
                    "session_id": session_id,
                    "intent": intent,
                    "variant": variant,
                    "ts": now,
                }
                events.append(shown_event)
                log_event(shown_event)

        variants = lead_capture.get("playbook_followup_variants", {})
        logged = lead_capture.get("playbook_variant_conversion_logged", [])
        if not isinstance(variants, dict):
            variants = {}
        if not isinstance(logged, list):
            logged = []
        if intent in variants and intent not in logged:
            conv_event = {
                "type": "lead_completed_after_variant",
                "tenant_id": tenant_id,
                "session_id": session_id,
                "intent": intent,
                "variant": variants.get(intent),
                "ts": now,
            }
            events.append(conv_event)
            log_event(conv_event)
            logged.append(intent)
            lead_capture["playbook_variant_conversion_logged"] = logged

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
        t = normalized_text.lower()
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

        bot_text = " ".join(parts) if parts else "Happy to help. What can I answer for you?"
        session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
        save_session(tenant_id, session_id, session)
        return Reply(text=bot_text, mode=AnswerMode.JSON_ONLY, events=events)

    # -------------------------
    # CONVERSATIONAL (LLM)
    # -------------------------
    conv_count = int(lead_capture.get("conv_answers_count", 0))

    # Otherwise answer normally with LLM
    try:
        small_context = build_small_client_context(client)
        result = llm_reply(client_context=small_context, session=session, user_text=normalized_text)
        bot_text = result.get("reply_text") or "Happy to help. What can I answer for you?"
    except Exception:
        bot_text = "Sorry, I'm having trouble right now. Please try again."

    # Count only actual conversational answers
    lead_capture["conv_answers_count"] = conv_count + 1
    session["lead_capture"] = lead_capture

    session["messages"].append({"role": "assistant", "text": bot_text, "ts": now})
    save_session(tenant_id, session_id, session)
    return Reply(text=bot_text, mode=AnswerMode.CONVERSATIONAL, events=events)

