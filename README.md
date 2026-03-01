# AI Lead Assistant v1

This project is a multi-tenant chatbot backend for lead conversion.
Current focus is health and fitness businesses.

## Current architecture
- `api/main.py`: FastAPI `POST /chat` endpoint.
- `core/engine.py`: routing, lead capture, session persistence.
- `core/llm.py`: structured LLM response.
- `data/sessions/`: conversation history per tenant/session.
- `logs/`: event logs.

## New: client config database foundation
Client configs can now be read from SQLite first, then JSON fallback:
- DB file: `data/app.db`
- Table: `tenant_clients (tenant_id, client_json, updated_at)`
- Loader: `core/client_store.py`

Behavior is unchanged for chatbot replies. This changes where tenant config/session data are sourced from.

## New: session storage in database
Chat sessions are now read/written from SQLite:
- Table: `tenant_sessions (tenant_id, session_id, session_json, created_at, updated_at)`
- Loader/saver: `core/session_store.py`
- Engine integration: `core/engine.py`

Legacy fallback remains in place for existing JSON session files in `data/sessions/...`.

## Bootstrap existing JSON clients into DB
Run:

```powershell
.\.venv\Scripts\python scripts\bootstrap_clients_to_db.py
```

After this, `load_client()` in `core/engine.py` will find tenants from DB first.

## Bootstrap existing JSON sessions into DB
Run:

```powershell
.\.venv\Scripts\python scripts\bootstrap_sessions_to_db.py
```

After this, existing sessions from `data/sessions/` are available in `tenant_sessions`.

## Admin onboarding endpoint
You can now onboard/update tenants with:

- `POST /admin/tenants/upsert`
- Header required: `x-admin-key: <ADMIN_API_KEY>`
- `DELETE /admin/tenants/{tenant_id}` for tenant removal
- `GET /admin/tenants/{tenant_id}/sessions/{session_id}/lead-status` for lead delivery status

### Admin API key setup
1. Set a strong key in your environment or `.env` file:

```powershell
ADMIN_API_KEY=replace_with_a_long_random_secret
```

2. Restart the API server after changing env vars.

3. Call admin endpoints with:

```http
x-admin-key: replace_with_a_long_random_secret
```

### Admin rate limiting
`/admin/*` endpoints are rate-limited by client IP (in-memory):

- `ADMIN_RATE_LIMIT_WINDOW_SECONDS` (default: `60`)
- `ADMIN_RATE_LIMIT_MAX_REQUESTS` (default: `20`)

If exceeded, API returns `429 Too Many Requests`.

Request body:

```json
{
  "tenant_id": "demo_gym",
  "client": {
    "business_name": "Demo Gym",
    "website": "https://demo-gym.com",
    "address": { "primary": "New York, NY" },
    "hours": { "link": "https://demo-gym.com/hours" },
    "pricing_policy": {
      "link": "https://demo-gym.com/pricing",
      "allow_exact_prices_before_phone": false
    },
    "lead_delivery": {
      "enabled": true,
      "webhook_url": "https://hooks.example.com/lead-captured",
      "webhook_secret": "replace_with_shared_secret",
      "timeout_seconds": 5,
      "max_attempts": 3
    },
    "lead_capture": {
      "required_fields": ["first_name", "phone"],
      "prompt_order": ["first_name", "phone"],
      "prompts": {
        "first_name": "What is your first name?",
        "phone": "What is your phone number?"
      }
    }
  }
}
```

If validation fails, the API returns `400` with a helpful error message.
If admin key is missing/invalid, the API returns `401`.

## Lead webhook delivery
When a lead becomes complete (required fields captured), the engine can POST to a tenant webhook.

Configure per tenant in `lead_delivery`:
- `enabled` (bool, optional, default `true` if URL exists)
- `webhook_url` (string)
- `webhook_secret` (string, optional; enables HMAC signing)
- `timeout_seconds` (number, optional, default `5`)
- `max_attempts` (int, optional, default `3`)

Webhook payload fields:
- `event_type` (`lead_captured`)
- `ts`
- `tenant_id`
- `session_id`
- `business_name`
- `intent`
- `lead` (captured lead object)

Headers:
- `x-lead-event: lead_captured`
- `x-tenant-id: <tenant_id>`
- `x-signature-sha256: <hex>` when `webhook_secret` is configured

Delivery events are logged in `logs/events_YYYY-MM-DD.jsonl` as:
- `lead_webhook_delivered`
- `lead_webhook_failed`

Lead status API returns:
- `lead_captured`
- `lead_delivery_sent`
- `lead_delivery_failed`
- `lead_delivery_attempts`
- `lead_delivery_last_error`
- `lead_fields`

## Admin audit logging
All `/admin/*` requests are automatically audit-logged to:

- `logs/admin_audit_YYYY-MM-DD.jsonl`

Each event includes:
- method, path, status code
- authenticated actor fingerprint (never raw API key)
- admin action (when set by endpoint)
- tenant_id (when present)
- timestamp and client IP

## Why this matters
- JSON files are fine for prototyping.
- DB storage is required for scaling to many clients, admin tools, analytics, and safer updates.
- This is step 1 toward full multi-tenant SaaS architecture.
