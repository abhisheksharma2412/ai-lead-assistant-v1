import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

DATA_DIR = Path("data")
DB_PATH = DATA_DIR / "app.db"


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_client_table() -> None:
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tenant_clients (
                tenant_id TEXT PRIMARY KEY,
                client_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def get_client_from_db(tenant_id: str) -> Optional[Dict[str, Any]]:
    ensure_client_table()
    with _connect() as conn:
        row = conn.execute(
            "SELECT client_json FROM tenant_clients WHERE tenant_id = ?",
            (tenant_id,),
        ).fetchone()

    if row is None:
        return None

    return json.loads(row["client_json"])


def upsert_client_in_db(tenant_id: str, client: Dict[str, Any]) -> None:
    ensure_client_table()
    now = datetime.now(timezone.utc).isoformat()
    payload = json.dumps(client, ensure_ascii=False)

    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO tenant_clients (tenant_id, client_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(tenant_id) DO UPDATE SET
                client_json = excluded.client_json,
                updated_at = excluded.updated_at
            """,
            (tenant_id, payload, now),
        )
        conn.commit()


def delete_client_from_db(tenant_id: str) -> bool:
    ensure_client_table()
    with _connect() as conn:
        result = conn.execute(
            "DELETE FROM tenant_clients WHERE tenant_id = ?",
            (tenant_id,),
        )
        conn.commit()
    return result.rowcount > 0
