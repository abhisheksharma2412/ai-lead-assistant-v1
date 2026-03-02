import core.engine as engine


def test_lead_webhook_sent_once_after_required_fields(
    isolated_storage,
    app_client,
    admin_headers,
    base_client_payload,
    monkeypatch,
):
    payload = dict(base_client_payload)
    payload["lead_delivery"] = {
        "enabled": True,
        "webhook_url": "https://example.invalid/webhook",
        "max_attempts": 3,
    }

    upsert = app_client.post(
        "/admin/tenants/upsert",
        json={"tenant_id": "tenant_flow", "client": payload},
        headers=admin_headers,
    )
    assert upsert.status_code == 200

    calls = {"n": 0}

    def fake_deliver(**kwargs):
        calls["n"] += 1
        return {"attempted": True, "success": True, "status_code": 200}

    monkeypatch.setattr(engine, "deliver_lead_webhook", fake_deliver)

    s = "flow_s1"
    r1 = app_client.post("/chat", json={"tenant_id": "tenant_flow", "session_id": s, "message": "pricing please"})
    r2 = app_client.post("/chat", json={"tenant_id": "tenant_flow", "session_id": s, "message": "Alex"})
    r3 = app_client.post("/chat", json={"tenant_id": "tenant_flow", "session_id": s, "message": "5551112222"})
    r4 = app_client.post("/chat", json={"tenant_id": "tenant_flow", "session_id": s, "message": "pricing please"})

    assert r1.status_code == 200 and r1.json()["mode"] == "handoff"
    assert r2.status_code == 200 and r2.json()["mode"] == "handoff"
    assert r3.status_code == 200 and r3.json()["mode"] == "json_only"
    assert r4.status_code == 200 and r4.json()["mode"] == "json_only"
    assert calls["n"] == 1

    status = app_client.get(
        f"/admin/tenants/tenant_flow/sessions/{s}/lead-status",
        headers=admin_headers,
    )
    assert status.status_code == 200
    body = status.json()
    assert body["lead_captured"] is True
    assert body["lead_delivery_sent"] is True
    assert body["lead_delivery_attempts"] == 1


def test_invalid_first_name_phrase_is_rejected(
    isolated_storage,
    app_client,
    admin_headers,
    base_client_payload,
):
    upsert = app_client.post(
        "/admin/tenants/upsert",
        json={"tenant_id": "tenant_name_guard", "client": base_client_payload},
        headers=admin_headers,
    )
    assert upsert.status_code == 200

    s = "name_guard_s1"
    r1 = app_client.post("/chat", json={"tenant_id": "tenant_name_guard", "session_id": s, "message": "pricing please"})
    r2 = app_client.post("/chat", json={"tenant_id": "tenant_name_guard", "session_id": s, "message": "just told you"})

    assert r1.status_code == 200 and r1.json()["mode"] == "handoff"
    assert r2.status_code == 200 and r2.json()["mode"] == "handoff"
    assert "first name" in (r2.json()["reply"] or "").lower()


def test_frustration_reply_acknowledges_known_field(
    isolated_storage,
    app_client,
    admin_headers,
    base_client_payload,
):
    upsert = app_client.post(
        "/admin/tenants/upsert",
        json={"tenant_id": "tenant_frustration", "client": base_client_payload},
        headers=admin_headers,
    )
    assert upsert.status_code == 200

    s = "frustration_s1"
    app_client.post("/chat", json={"tenant_id": "tenant_frustration", "session_id": s, "message": "pricing please"})
    app_client.post("/chat", json={"tenant_id": "tenant_frustration", "session_id": s, "message": "Alex"})
    r = app_client.post("/chat", json={"tenant_id": "tenant_frustration", "session_id": s, "message": "i already told you"})

    assert r.status_code == 200
    reply = (r.json().get("reply") or "").lower()
    assert "i hear you" in reply
    assert "still need your phone" in reply
    assert "first name" in reply


def test_duplicate_prompt_guard_changes_reask_text(
    isolated_storage,
    app_client,
    admin_headers,
    base_client_payload,
):
    upsert = app_client.post(
        "/admin/tenants/upsert",
        json={"tenant_id": "tenant_dup_guard", "client": base_client_payload},
        headers=admin_headers,
    )
    assert upsert.status_code == 200

    s = "dup_guard_s1"
    r1 = app_client.post("/chat", json={"tenant_id": "tenant_dup_guard", "session_id": s, "message": "pricing please"})
    r2 = app_client.post("/chat", json={"tenant_id": "tenant_dup_guard", "session_id": s, "message": "???"})

    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["mode"] == "handoff" and r2.json()["mode"] == "handoff"
    assert r1.json()["reply"] != r2.json()["reply"]
