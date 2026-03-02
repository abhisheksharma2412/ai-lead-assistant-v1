import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, List

DATA_DIR = Path("data")
DB_PATH = DATA_DIR / "app.db"


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_session_table() -> None:
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tenant_sessions (
                tenant_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                session_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (tenant_id, session_id)
            )
            """
        )
        conn.commit()


def get_session_from_db(tenant_id: str, session_id: str) -> Optional[Dict[str, Any]]:
    ensure_session_table()
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT session_json
            FROM tenant_sessions
            WHERE tenant_id = ? AND session_id = ?
            """,
            (tenant_id, session_id),
        ).fetchone()

    if row is None:
        return None

    return json.loads(row["session_json"])


def upsert_session_in_db(tenant_id: str, session_id: str, session: Dict[str, Any]) -> None:
    ensure_session_table()
    now = datetime.now(timezone.utc).isoformat()
    created_at = str(session.get("created_at") or now)
    payload = json.dumps(session, ensure_ascii=False)

    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO tenant_sessions (tenant_id, session_id, session_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(tenant_id, session_id) DO UPDATE SET
                session_json = excluded.session_json,
                updated_at = excluded.updated_at
            """,
            (tenant_id, session_id, payload, created_at, now),
        )
        conn.commit()


def list_sessions_for_tenant(tenant_id: str) -> List[Dict[str, Any]]:
    ensure_session_table()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT session_json
            FROM tenant_sessions
            WHERE tenant_id = ?
            """,
            (tenant_id,),
        ).fetchall()

    out: List[Dict[str, Any]] = []
    for row in rows:
        try:
            out.append(json.loads(row["session_json"]))
        except Exception:
            continue
    return out
