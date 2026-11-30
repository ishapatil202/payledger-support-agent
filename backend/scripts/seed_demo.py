"""Load demo accounts into Neon and create the actions table.

  python -m scripts.seed_demo          # create tables, load or refresh accounts
  python -m scripts.seed_demo --reset  # also delete all saved actions (clean demo)
"""

import json
import sys

from app.config import REPO_ROOT
from app.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS demo_accounts (
    account_id  TEXT PRIMARY KEY,
    data        JSONB NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS actions (
    id           TEXT PRIMARY KEY,
    account_id   TEXT NOT NULL,
    action_type  TEXT NOT NULL,
    params       JSONB NOT NULL,
    session_id   TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def main() -> None:
    accounts = json.loads((REPO_ROOT / "data" / "demo_accounts.json").read_text())["accounts"]
    with connect() as conn:
        conn.execute(SCHEMA)
        for account in accounts:
            conn.execute(
                """INSERT INTO demo_accounts (account_id, data) VALUES (%s, %s)
                   ON CONFLICT (account_id) DO UPDATE SET data = EXCLUDED.data, updated_at = now()""",
                (account["account_id"], json.dumps(account)),
            )
        if "--reset" in sys.argv:
            conn.execute("DELETE FROM actions")
            print("Deleted all saved actions.")
        conn.commit()
    print(f"Loaded {len(accounts)} demo accounts into Neon.")


if __name__ == "__main__":
    main()
