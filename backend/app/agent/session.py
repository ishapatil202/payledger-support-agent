"""Conversation memory stored in Postgres, shared by chat and voice.

Only the conversation (user and assistant messages) and a few facts
(verification, pending action) are kept between turns. Raw tool outputs are not
stored; account data is fetched fresh each turn, so it is never stale.
"""

import json

from app.db import connect

MAX_HISTORY_MESSAGES = 20

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id          TEXT PRIMARY KEY,
    data        JSONB NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def new_session() -> dict:
    return {"history": [], "verified": None, "failed_attempts": 0, "locked_until": None,
            "pending": None, "pending_turn": None, "turn": 0}


def load_session(session_id: str) -> dict:
    with connect() as conn:
        conn.execute(SCHEMA)
        row = conn.execute("SELECT data FROM sessions WHERE id = %s", (session_id,)).fetchone()
        conn.commit()
    return {**new_session(), **row[0]} if row else new_session()


def save_session(session_id: str, session: dict) -> None:
    session["history"] = session["history"][-MAX_HISTORY_MESSAGES:]
    with connect() as conn:
        conn.execute(
            """INSERT INTO sessions (id, data) VALUES (%s, %s)
               ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data, updated_at = now()""",
            (session_id, json.dumps(session)),
        )
        conn.commit()
