from typing import Any, Dict


def build_small_client_context(client: dict) -> dict:
    """
    Build a minimal client context used by the LLM prompt.
    Keeps only fields needed for answering common business questions.
    """
    address = client.get("address", {}) if isinstance(client.get("address"), dict) else {}

    location: Dict[str, Any] = {}
    if "primary" in address:
        location["primary"] = address.get("primary")
    if "notes" in address:
        location["notes"] = address.get("notes")

    contact: Dict[str, Any] = {}
    for key in ("phone", "email"):
        value = client.get(key)
        if value:
            contact[key] = value
    contact_links = client.get("contact", {})
    if isinstance(contact_links, dict):
        for key in ("phone", "email"):
            value = contact_links.get(key)
            if value and key not in contact:
                contact[key] = value

    intent_links = client.get("v1_intent_links", {})
    links = {
        "website": client.get("website"),
        "trial": (intent_links.get("trial") if isinstance(intent_links, dict) else None),
        "schedule": (intent_links.get("schedule") if isinstance(intent_links, dict) else None),
        "pricing": (intent_links.get("pricing") if isinstance(intent_links, dict) else None),
    }

    return {
        "business_name": client.get("business_name"),
        "industry": client.get("industry"),
        "hours": client.get("hours"),
        "location": location,
        "contact": contact,
        "links": links,
        "offerings": client.get("offerings"),
        "lead_capture": client.get("lead_capture"),
    }
