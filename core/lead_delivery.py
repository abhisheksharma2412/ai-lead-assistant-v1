import hashlib
import hmac
import json
from typing import Any, Dict

import httpx


def deliver_lead_webhook(
    *,
    client: Dict[str, Any],
    tenant_id: str,
    session_id: str,
    lead: Dict[str, Any],
    intent: str | None,
    ts: str,
) -> Dict[str, Any]:
    delivery = client.get("lead_delivery", {})
    if not isinstance(delivery, dict):
        return {"attempted": False, "reason": "invalid_config"}

    webhook_url = delivery.get("webhook_url")
    if not webhook_url:
        return {"attempted": False, "reason": "not_configured"}

    enabled = delivery.get("enabled", True)
    if not enabled:
        return {"attempted": False, "reason": "disabled"}

    payload = {
        "event_type": "lead_captured",
        "ts": ts,
        "tenant_id": tenant_id,
        "session_id": session_id,
        "business_name": client.get("business_name"),
        "intent": intent,
        "lead": lead,
    }
    payload_json = json.dumps(payload, ensure_ascii=False)

    headers = {
        "content-type": "application/json",
        "x-lead-event": "lead_captured",
        "x-tenant-id": tenant_id,
    }

    secret = delivery.get("webhook_secret")
    if secret:
        signature = hmac.new(
            secret.encode("utf-8"),
            payload_json.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        headers["x-signature-sha256"] = signature

    timeout_seconds = float(delivery.get("timeout_seconds", 5.0))

    try:
        resp = httpx.post(
            webhook_url,
            content=payload_json.encode("utf-8"),
            headers=headers,
            timeout=timeout_seconds,
        )
        if 200 <= resp.status_code < 300:
            return {"attempted": True, "success": True, "status_code": resp.status_code}
        return {
            "attempted": True,
            "success": False,
            "status_code": resp.status_code,
            "error": (resp.text or "")[:300],
        }
    except Exception as e:
        return {"attempted": True, "success": False, "error": str(e)}
