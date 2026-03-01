import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.client_store import upsert_client_in_db
from core.schema import validate_client


def main() -> None:
    clients_dir = Path("data") / "clients"
    files = sorted(clients_dir.glob("*.json"))
    if not files:
        print("No client JSON files found in data/clients.")
        return

    imported = 0
    for path in files:
        tenant_id = path.stem
        client = json.loads(path.read_text(encoding="utf-8"))
        validate_client(client)
        upsert_client_in_db(tenant_id, client)
        imported += 1
        print(f"Imported tenant '{tenant_id}' from {path}")

    print(f"Done. Imported {imported} tenant config(s) into data/app.db")


if __name__ == "__main__":
    main()
