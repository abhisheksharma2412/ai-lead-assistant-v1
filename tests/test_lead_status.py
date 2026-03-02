from core.session_store import upsert_session_in_db


def test_lead_status_endpoint_for_delivered_lead(isolated_storage, app_client, admin_headers):
    upsert_session_in_db(
        "tenant_status",
        "s_ok",
        {
            "tenant_id": "tenant_status",
            "session_id": "s_ok",
            "created_at": "2026-01-01T00:00:00",
            "messages": [],
            "lead": {"first_name": "Alex", "phone": "5551112222"},
            "lead_capture": {"lead_delivery_sent": True, "lead_delivery_attempts": 1},
        },
    )

    r = app_client.get("/admin/tenants/tenant_status/sessions/s_ok/lead-status", headers=admin_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["lead_captured"] is True
    assert body["lead_delivery_sent"] is True
    assert body["lead_delivery_failed"] is False
    assert body["lead_delivery_attempts"] == 1


def test_lead_status_endpoint_for_failed_delivery(isolated_storage, app_client, admin_headers):
    upsert_session_in_db(
        "tenant_status",
        "s_fail",
        {
            "tenant_id": "tenant_status",
            "session_id": "s_fail",
            "created_at": "2026-01-01T00:00:00",
            "messages": [],
            "lead": {"first_name": "Sam"},
            "lead_capture": {
                "lead_delivery_sent": False,
                "lead_delivery_attempts": 2,
                "lead_delivery_last_error": "network timeout",
            },
        },
    )

    r = app_client.get("/admin/tenants/tenant_status/sessions/s_fail/lead-status", headers=admin_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["lead_captured"] is True
    assert body["lead_delivery_sent"] is False
    assert body["lead_delivery_failed"] is True
    assert body["lead_delivery_attempts"] == 2
    assert body["lead_delivery_last_error"] == "network timeout"


def test_lead_status_404_for_missing_session(isolated_storage, app_client, admin_headers):
    r = app_client.get("/admin/tenants/tenant_status/sessions/missing/lead-status", headers=admin_headers)
    assert r.status_code == 404
