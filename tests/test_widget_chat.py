def test_widget_chat_allows_configured_origin(isolated_storage, app_client, admin_headers, base_client_payload):
    payload = dict(base_client_payload)
    payload["widget"] = {"allowed_origins": ["https://site.example"]}
    upsert = app_client.post(
        "/admin/tenants/upsert",
        json={"tenant_id": "tenant_widget", "client": payload},
        headers=admin_headers,
    )
    assert upsert.status_code == 200

    r = app_client.post(
        "/chat/widget",
        json={"tenant_id": "tenant_widget", "session_id": "w1", "message": "What are your hours?"},
        headers={"Origin": "https://site.example"},
    )
    assert r.status_code == 200
    assert r.json()["mode"] == "json_only"
    assert r.headers.get("Access-Control-Allow-Origin") == "https://site.example"


def test_widget_chat_blocks_unconfigured_origin(isolated_storage, app_client, admin_headers, base_client_payload):
    payload = dict(base_client_payload)
    payload["widget"] = {"allowed_origins": ["https://site.example"]}
    upsert = app_client.post(
        "/admin/tenants/upsert",
        json={"tenant_id": "tenant_widget_block", "client": payload},
        headers=admin_headers,
    )
    assert upsert.status_code == 200

    r = app_client.post(
        "/chat/widget",
        json={"tenant_id": "tenant_widget_block", "session_id": "w1", "message": "What are your hours?"},
        headers={"Origin": "https://evil.example"},
    )
    assert r.status_code == 403
