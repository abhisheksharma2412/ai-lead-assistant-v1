from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

import api.main as api_main
import core.admin_security as admin_security
import core.client_store as client_store
import core.engine as engine
import core.rate_limit as rate_limit
import core.session_store as session_store


@pytest.fixture
def isolated_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    logs_dir = tmp_path / "logs"
    data_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(client_store, "DATA_DIR", data_dir)
    monkeypatch.setattr(client_store, "DB_PATH", data_dir / "app.db")
    monkeypatch.setattr(session_store, "DATA_DIR", data_dir)
    monkeypatch.setattr(session_store, "DB_PATH", data_dir / "app.db")
    monkeypatch.setattr(engine, "DATA_DIR", data_dir)
    monkeypatch.setattr(engine, "CLIENTS_DIR", data_dir / "clients")
    monkeypatch.setattr(engine, "SESSIONS_DIR", data_dir / "sessions")
    monkeypatch.setattr(engine, "LOGS_DIR", logs_dir)
    monkeypatch.setattr(admin_security, "LOGS_DIR", logs_dir)
    return tmp_path


@pytest.fixture
def app_client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("ADMIN_API_KEY", "test_admin_key")
    api_main.admin_rate_limiter = rate_limit.InMemoryRateLimiter(
        rate_limit.RateLimitConfig(window_seconds=60, max_requests=1000)
    )
    return TestClient(api_main.app)


@pytest.fixture
def admin_headers() -> Dict[str, str]:
    return {"x-admin-key": "test_admin_key"}


@pytest.fixture
def base_client_payload() -> Dict[str, Any]:
    return {
        "business_name": "Test Gym",
        "website": "https://test-gym.com",
        "address": {"primary": "Austin, TX"},
        "hours": {"staffed_hours": "Mon-Fri 6am-8pm", "link": "https://test-gym.com/hours"},
        "pricing_policy": {
            "link": "https://test-gym.com/pricing",
            "allow_exact_prices_before_phone": False,
            "summary": [{"label": "Unlimited", "amount_display": "$199/mo"}],
        },
        "lead_capture": {
            "required_fields": ["first_name", "phone"],
            "prompt_order": ["first_name", "phone"],
            "prompts": {"first_name": "What is your first name?", "phone": "What is your phone?"},
        },
    }
