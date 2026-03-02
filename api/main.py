# api/main.py
from typing import Any, Dict
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from core.engine import load_client, reply
from core.schema import validate_client, ClientConfigError
from core.client_store import delete_client_from_db, upsert_client_in_db
from core.session_store import get_session_from_db, list_sessions_for_tenant
from core.admin_security import (
    log_admin_audit_event,
    require_admin_auth,
    set_admin_action,
)
from core.rate_limit import InMemoryRateLimiter, load_admin_rate_limit_config
from core.quality import analyze_session_quality

app = FastAPI()
admin_rate_limiter = InMemoryRateLimiter(load_admin_rate_limit_config())
WEB_DIR = Path(__file__).resolve().parents[1] / "web"
if WEB_DIR.exists():
    app.mount("/widget", StaticFiles(directory=str(WEB_DIR), html=True), name="widget")


class ChatRequest(BaseModel):
    tenant_id: str
    session_id: str
    message: str


class ChatResponse(BaseModel):
    reply: str
    mode: str


class WidgetChatRequest(BaseModel):
    tenant_id: str
    session_id: str
    message: str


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


class TenantAnalyticsResponse(BaseModel):
    ok: bool
    tenant_id: str
    total_sessions: int
    total_messages: int
    leads_captured: int
    lead_delivery_sent: int
    lead_delivery_failed: int
    lead_conversion_rate: float


class SessionQualityResponse(BaseModel):
    ok: bool
    tenant_id: str
    session_id: str
    quality_score: int
    summary: str
    issues: list[Dict[str, Any]]
    suggestions: list[str]
    message_count: int


def _widget_allowed_origins(tenant_id: str) -> list[str]:
    client = load_client(tenant_id)
    widget = client.get("widget", {})
    if not isinstance(widget, dict):
        return []
    allowed = widget.get("allowed_origins", [])
    if not isinstance(allowed, list):
        return []
    return [x.strip() for x in allowed if isinstance(x, str) and x.strip()]


def _origin_is_allowed(origin: str, allowed_origins: list[str]) -> bool:
    if "*" in allowed_origins:
        return True
    return origin in allowed_origins


def _cors_headers(origin: str) -> dict[str, str]:
    return {
        "Access-Control-Allow-Origin": origin,
        "Vary": "Origin",
        "Access-Control-Allow-Headers": "Content-Type",
        "Access-Control-Allow-Methods": "POST, OPTIONS",
    }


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


@app.options("/chat/widget")
def chat_widget_preflight(request: Request, tenant_id: str):
    origin = request.headers.get("origin")
    if not origin:
        raise HTTPException(status_code=400, detail="Origin header is required for widget endpoint.")

    allowed = _widget_allowed_origins(tenant_id)
    if not _origin_is_allowed(origin, allowed):
        raise HTTPException(status_code=403, detail="Origin is not allowed for this tenant.")

    return Response(status_code=204, headers=_cors_headers(origin))


@app.post("/chat/widget", response_model=ChatResponse)
def chat_widget(req: WidgetChatRequest, request: Request):
    origin = request.headers.get("origin")
    if not origin:
        raise HTTPException(status_code=400, detail="Origin header is required for widget endpoint.")

    allowed = _widget_allowed_origins(req.tenant_id)
    if not _origin_is_allowed(origin, allowed):
        raise HTTPException(status_code=403, detail="Origin is not allowed for this tenant.")

    r = reply(req.tenant_id, req.session_id, req.message)
    response = JSONResponse(
        status_code=200,
        content=ChatResponse(reply=r.text, mode=r.mode.value).model_dump(),
    )
    for k, v in _cors_headers(origin).items():
        response.headers[k] = v
    return response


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


@app.get("/admin/tenants/{tenant_id}/analytics", response_model=TenantAnalyticsResponse)
def get_tenant_analytics(
    tenant_id: str,
    request: Request,
    _: str = Depends(require_admin_auth),
):
    set_admin_action(request, action="tenant_analytics_read", tenant_id=tenant_id)
    sessions = list_sessions_for_tenant(tenant_id)

    total_sessions = len(sessions)
    total_messages = 0
    leads_captured = 0
    lead_delivery_sent = 0
    lead_delivery_failed = 0

    for s in sessions:
        messages = s.get("messages", [])
        if isinstance(messages, list):
            total_messages += len(messages)

        lead = s.get("lead", {})
        if isinstance(lead, dict) and lead:
            leads_captured += 1

        lead_capture = s.get("lead_capture", {})
        if not isinstance(lead_capture, dict):
            continue

        sent = bool(lead_capture.get("lead_delivery_sent", False))
        attempts = int(lead_capture.get("lead_delivery_attempts", 0))
        last_error = lead_capture.get("lead_delivery_last_error")
        failed = (not sent) and attempts > 0 and bool(last_error)

        if sent:
            lead_delivery_sent += 1
        if failed:
            lead_delivery_failed += 1

    conversion_rate = (leads_captured / total_sessions) if total_sessions > 0 else 0.0

    return TenantAnalyticsResponse(
        ok=True,
        tenant_id=tenant_id,
        total_sessions=total_sessions,
        total_messages=total_messages,
        leads_captured=leads_captured,
        lead_delivery_sent=lead_delivery_sent,
        lead_delivery_failed=lead_delivery_failed,
        lead_conversion_rate=round(conversion_rate, 4),
    )


@app.get("/admin/tenants/{tenant_id}/sessions/{session_id}/quality", response_model=SessionQualityResponse)
def get_session_quality(
    tenant_id: str,
    session_id: str,
    request: Request,
    _: str = Depends(require_admin_auth),
):
    set_admin_action(request, action="session_quality_read", tenant_id=tenant_id)
    session = get_session_from_db(tenant_id, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found.")

    q = analyze_session_quality(session)
    return SessionQualityResponse(
        ok=True,
        tenant_id=tenant_id,
        session_id=session_id,
        quality_score=int(q["quality_score"]),
        summary=str(q["summary"]),
        issues=list(q["issues"]),
        suggestions=list(q["suggestions"]),
        message_count=int(q["message_count"]),
    )
