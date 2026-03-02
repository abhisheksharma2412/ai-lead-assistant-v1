import hashlib
import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import Header, HTTPException, Request

LOGS_DIR = Path("logs")


def _key_fingerprint(key: str) -> str:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return digest[:12]


def require_admin_auth(
    request: Request,
    x_admin_key: str | None = Header(default=None, alias="x-admin-key"),
) -> str:
    expected_key = os.getenv("ADMIN_API_KEY")
    if not expected_key:
        raise HTTPException(status_code=500, detail="ADMIN_API_KEY is not configured on server.")

    if not x_admin_key or not secrets.compare_digest(x_admin_key, expected_key):
        raise HTTPException(status_code=401, detail="Invalid admin API key.")

    actor = f"admin_key:{_key_fingerprint(x_admin_key)}"
    request.state.admin_actor = actor
    return actor


def set_admin_action(request: Request, action: str, tenant_id: Optional[str] = None) -> None:
    request.state.admin_action = action
    if tenant_id:
        request.state.admin_tenant_id = tenant_id


def log_admin_audit_event(
    *,
    request: Request,
    status_code: int,
    detail: Optional[str] = None,
) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    path = LOGS_DIR / f"admin_audit_{day}.jsonl"

    event = {
        "type": "admin_request",
        "ts": datetime.now(timezone.utc).isoformat(),
        "method": request.method,
        "path": request.url.path,
        "status_code": status_code,
        "actor": getattr(request.state, "admin_actor", "unauthenticated"),
        "action": getattr(request.state, "admin_action", None),
        "tenant_id": getattr(request.state, "admin_tenant_id", None),
        "client_ip": request.client.host if request.client else None,
        "detail": detail,
    }

    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")
