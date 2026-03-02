from core.session_store import upsert_session_in_db


def test_session_quality_healthy(isolated_storage, app_client, admin_headers):
    upsert_session_in_db(
        "tenant_quality",
        "s_good",
        {
            "tenant_id": "tenant_quality",
            "session_id": "s_good",
            "created_at": "2026-01-01T00:00:00",
            "messages": [
                {"role": "user", "text": "pricing please"},
                {"role": "assistant", "text": "What's your first name?"},
                {"role": "user", "text": "Alex"},
                {"role": "assistant", "text": "What's your phone number?"},
                {"role": "user", "text": "5551112222"},
                {"role": "assistant", "text": "View full details: https://x/pricing"},
            ],
            "lead": {"first_name": "Alex", "phone": "5551112222"},
            "lead_capture": {"lead_delivery_sent": True, "lead_delivery_attempts": 1},
        },
    )

    r = app_client.get(
        "/admin/tenants/tenant_quality/sessions/s_good/quality",
        headers=admin_headers,
    )
    assert r.status_code == 200
    body = r.json()
    assert body["summary"] == "healthy"
    assert body["quality_score"] >= 85
    assert body["issues"] == []


def test_session_quality_flags_problems(isolated_storage, app_client, admin_headers):
    upsert_session_in_db(
        "tenant_quality",
        "s_bad",
        {
            "tenant_id": "tenant_quality",
            "session_id": "s_bad",
            "created_at": "2026-01-01T00:00:00",
            "messages": [
                {"role": "user", "text": "i already told you"},
                {"role": "assistant", "text": "What's your first name?"},
                {"role": "assistant", "text": "What's your first name?"},
                {"role": "assistant", "text": "Sorry — I’m having trouble right now. Try again?"},
            ],
            "lead": {"first_name": "Sam"},
            "lead_capture": {
                "lead_delivery_sent": False,
                "lead_delivery_attempts": 1,
                "lead_delivery_last_error": "timeout",
            },
        },
    )

    r = app_client.get(
        "/admin/tenants/tenant_quality/sessions/s_bad/quality",
        headers=admin_headers,
    )
    assert r.status_code == 200
    body = r.json()
    codes = {x["code"] for x in body["issues"]}
    assert "user_frustration_detected" in codes
    assert "repeated_assistant_message" in codes
    assert "lead_not_delivered" in codes
    assert "assistant_error_fallback" in codes
    assert body["summary"] in {"needs_attention", "poor"}
