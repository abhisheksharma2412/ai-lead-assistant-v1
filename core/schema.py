# core/schema.py
from typing import Dict, Any, List


class ClientConfigError(Exception):
    pass


def validate_client(client: Dict[str, Any]) -> None:
    required_top = ["business_name", "website", "address", "hours", "pricing_policy", "lead_capture"]
    missing = [k for k in required_top if k not in client]
    if missing:
        raise ClientConfigError(f"Client config missing required keys: {missing}")

    # address object checks
    if not isinstance(client["address"], dict) or "primary" not in client["address"]:
        raise ClientConfigError("address must be an object with at least 'primary'")

    # hours object checks
    if not isinstance(client["hours"], dict) or "link" not in client["hours"]:
        raise ClientConfigError("hours must be an object with at least 'link'")

    # pricing_policy object checks
    pp = client["pricing_policy"]
    if not isinstance(pp, dict) or "link" not in pp or "allow_exact_prices_before_phone" not in pp:
        raise ClientConfigError("pricing_policy must be an object with 'link' and 'allow_exact_prices_before_phone'")

    lead = client.get("lead_capture", {})
    if not isinstance(lead, dict):
        raise ClientConfigError("lead_capture must be an object")

    required_fields = lead.get("required_fields")
    if not isinstance(required_fields, list) or not required_fields:
        raise ClientConfigError("lead_capture.required_fields must be a non-empty list")

    prompt_order = lead.get("prompt_order")
    if not isinstance(prompt_order, list) or not prompt_order:
        raise ClientConfigError("lead_capture.prompt_order must be a non-empty list")

    prompts = lead.get("prompts", {})
    if not isinstance(prompts, dict):
        raise ClientConfigError("lead_capture.prompts must be an object")

    # Every field in prompt_order must have a prompt
    missing_prompts = [f for f in prompt_order if f not in prompts]
    if missing_prompts:
        raise ClientConfigError(f"lead_capture.prompts missing prompts for: {missing_prompts}")

    # required_fields must appear somewhere in prompt_order
    missing_required = [f for f in required_fields if f not in prompt_order]
    if missing_required:
        raise ClientConfigError(f"required_fields not present in prompt_order: {missing_required}")

    # Optional lead delivery config checks
    ld = client.get("lead_delivery")
    if ld is not None:
        if not isinstance(ld, dict):
            raise ClientConfigError("lead_delivery must be an object when provided")

        if "enabled" in ld and not isinstance(ld["enabled"], bool):
            raise ClientConfigError("lead_delivery.enabled must be a boolean")

        if "webhook_url" in ld and not isinstance(ld["webhook_url"], str):
            raise ClientConfigError("lead_delivery.webhook_url must be a string")

        if "webhook_secret" in ld and not isinstance(ld["webhook_secret"], str):
            raise ClientConfigError("lead_delivery.webhook_secret must be a string")

        if "timeout_seconds" in ld:
            try:
                t = float(ld["timeout_seconds"])
                if t <= 0:
                    raise ValueError("timeout must be positive")
            except Exception:
                raise ClientConfigError("lead_delivery.timeout_seconds must be a positive number")

        if "max_attempts" in ld:
            if not isinstance(ld["max_attempts"], int) or ld["max_attempts"] <= 0:
                raise ClientConfigError("lead_delivery.max_attempts must be a positive integer")

    # Optional widget config checks
    widget = client.get("widget")
    if widget is not None:
        if not isinstance(widget, dict):
            raise ClientConfigError("widget must be an object when provided")

        allowed_origins = widget.get("allowed_origins")
        if allowed_origins is not None:
            if not isinstance(allowed_origins, list) or not all(isinstance(x, str) for x in allowed_origins):
                raise ClientConfigError("widget.allowed_origins must be a list of strings")
