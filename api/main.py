# api/main.py
from typing import Any, Dict

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from core.engine import reply
from core.schema import validate_client, ClientConfigError
from core.client_store import delete_client_from_db, upsert_client_in_db
from core.session_store import get_session_from_db
from core.admin_security import (
    log_admin_audit_event,
    require_admin_auth,
    set_admin_action,
)
from core.rate_limit import InMemoryRateLimiter, load_admin_rate_limit_config

app = FastAPI()
admin_rate_limiter = InMemoryRateLimiter(load_admin_rate_limit_config())


class ChatRequest(BaseModel):
    tenant_id: str
    session_id: str
    message: str


class ChatResponse(BaseModel):
    reply: str
    mode: str


class TenantUpsertRequest(BaseModel):
    tenant_id: str
    client: Dict[str, Any]


class TenantUpsertResponse(BaseModel):
    ok: bool
    tenant_id: str


class TenantDeleteResponse(BaseModel):
    ok: bool
    tenant_id: str
    deleted: bool


class LeadStatusResponse(BaseModel):
    ok: bool
    tenant_id: str
    session_id: str
    lead_captured: bool
    lead_delivery_sent: bool
    lead_delivery_failed: bool
    lead_delivery_attempts: int
    lead_delivery_last_error: str | None
    lead_fields: Dict[str, Any]


@app.middleware("http")
async def admin_audit_middleware(request: Request, call_next):
    status_code = 500
    detail: str | None = None
    try:
        if request.url.path.startswith("/admin/"):
            client_ip = request.client.host if request.client else "unknown"
            if not admin_rate_limiter.allow(client_ip):
                status_code = 429
                detail = "Admin rate limit exceeded."
                return JSONResponse(status_code=429, content={"detail": detail})

        response = await call_next(request)
        status_code = response.status_code
        return response
    except Exception as exc:
        detail = str(exc)
        raise
    finally:
        if request.url.path.startswith("/admin/"):
            log_admin_audit_event(request=request, status_code=status_code, detail=detail)


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    r = reply(req.tenant_id, req.session_id, req.message)
    return ChatResponse(reply=r.text, mode=r.mode.value)


@app.post("/admin/tenants/upsert", response_model=TenantUpsertResponse)
def upsert_tenant(
    req: TenantUpsertRequest,
    request: Request,
    _: str = Depends(require_admin_auth),
):
    set_admin_action(request, action="tenant_upsert", tenant_id=req.tenant_id)

    try:
        validate_client(req.client)
    except ClientConfigError as e:
        raise HTTPException(status_code=400, detail=str(e))

    upsert_client_in_db(req.tenant_id, req.client)
    return TenantUpsertResponse(ok=True, tenant_id=req.tenant_id)


@app.delete("/admin/tenants/{tenant_id}", response_model=TenantDeleteResponse)
def delete_tenant(
    tenant_id: str,
    request: Request,
    _: str = Depends(require_admin_auth),
):
    set_admin_action(request, action="tenant_delete", tenant_id=tenant_id)
    deleted = delete_client_from_db(tenant_id)
    return TenantDeleteResponse(ok=True, tenant_id=tenant_id, deleted=deleted)


@app.get("/admin/tenants/{tenant_id}/sessions/{session_id}/lead-status", response_model=LeadStatusResponse)
def get_lead_status(
    tenant_id: str,
    session_id: str,
    request: Request,
    _: str = Depends(require_admin_auth),
):
    set_admin_action(request, action="lead_status_read", tenant_id=tenant_id)
    session = get_session_from_db(tenant_id, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found.")

    lead = session.get("lead", {}) if isinstance(session.get("lead"), dict) else {}
    lead_capture = session.get("lead_capture", {}) if isinstance(session.get("lead_capture"), dict) else {}

    lead_captured = bool(lead)
    sent = bool(lead_capture.get("lead_delivery_sent", False))
    attempts = int(lead_capture.get("lead_delivery_attempts", 0))
    last_error = lead_capture.get("lead_delivery_last_error")
    failed = (not sent) and attempts > 0 and bool(last_error)

    return LeadStatusResponse(
        ok=True,
        tenant_id=tenant_id,
        session_id=session_id,
        lead_captured=lead_captured,
        lead_delivery_sent=sent,
        lead_delivery_failed=failed,
        lead_delivery_attempts=attempts,
        lead_delivery_last_error=last_error,
        lead_fields=lead,
    )
