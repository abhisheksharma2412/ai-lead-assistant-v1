from core.session_store import upsert_session_in_db


def test_tenant_analytics_counts(isolated_storage, app_client, admin_headers):
    upsert_session_in_db(
        "tenant_metrics",
        "s1",
        {
            "tenant_id": "tenant_metrics",
            "session_id": "s1",
            "created_at": "2026-01-01T00:00:00",
            "messages": [{"role": "user", "text": "hi"}, {"role": "assistant", "text": "hey"}],
            "lead": {"first_name": "A", "phone": "5551112222"},
            "lead_capture": {"lead_delivery_sent": True, "lead_delivery_attempts": 1},
        },
    )
    upsert_session_in_db(
        "tenant_metrics",
        "s2",
        {
            "tenant_id": "tenant_metrics",
            "session_id": "s2",
            "created_at": "2026-01-01T00:00:00",
            "messages": [{"role": "user", "text": "pricing?"}],
            "lead": {},
            "lead_capture": {
                "lead_delivery_sent": False,
                "lead_delivery_attempts": 1,
                "lead_delivery_last_error": "timeout",
            },
        },
    )

    r = app_client.get("/admin/tenants/tenant_metrics/analytics", headers=admin_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["total_sessions"] == 2
    assert body["total_messages"] == 3
    assert body["leads_captured"] == 1
    assert body["lead_delivery_sent"] == 1
    assert body["lead_delivery_failed"] == 1
    assert body["lead_conversion_rate"] == 0.5
