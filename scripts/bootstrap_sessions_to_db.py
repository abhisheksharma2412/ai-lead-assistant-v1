import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.session_store import upsert_session_in_db


def main() -> None:
    sessions_root = Path("data") / "sessions"
    if not sessions_root.exists():
        print("No sessions directory found at data/sessions.")
        return

    imported = 0
    for tenant_dir in sorted(p for p in sessions_root.iterdir() if p.is_dir()):
        tenant_id = tenant_dir.name
        for session_file in sorted(tenant_dir.glob("*.json")):
            session_id = session_file.stem
            session = json.loads(session_file.read_text(encoding="utf-8"))
            upsert_session_in_db(tenant_id, session_id, session)
            imported += 1

    print(f"Done. Imported {imported} session(s) into data/app.db")


if __name__ == "__main__":
    main()
