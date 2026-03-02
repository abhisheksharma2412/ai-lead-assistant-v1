import api.main as api_main
import core.rate_limit as rate_limit


def test_admin_endpoint_requires_api_key(isolated_storage, app_client, base_client_payload):
    payload = {"tenant_id": "tenant_a", "client": base_client_payload}
    r = app_client.post("/admin/tenants/upsert", json=payload)
    assert r.status_code == 401


def test_admin_endpoint_rejects_wrong_api_key(isolated_storage, app_client, base_client_payload):
    payload = {"tenant_id": "tenant_a", "client": base_client_payload}
    r = app_client.post(
        "/admin/tenants/upsert",
        json=payload,
        headers={"x-admin-key": "wrong"},
    )
    assert r.status_code == 401


def test_admin_rate_limit_returns_429(isolated_storage, app_client, admin_headers, base_client_payload):
    api_main.admin_rate_limiter = rate_limit.InMemoryRateLimiter(
        rate_limit.RateLimitConfig(window_seconds=60, max_requests=2)
    )

    payload = {"tenant_id": "tenant_rate", "client": base_client_payload}
    r1 = app_client.post("/admin/tenants/upsert", json=payload, headers=admin_headers)
    r2 = app_client.post("/admin/tenants/upsert", json=payload, headers=admin_headers)
    r3 = app_client.post("/admin/tenants/upsert", json=payload, headers=admin_headers)

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
