"""Postgres (Neon) connection and schema."""

import psycopg

from app.config import get_settings


def connect() -> psycopg.Connection:
    # prepare_threshold=None: Neon's pooled connection (PgBouncer) can mix up
    # server-side prepared statements between clients, so we turn them off.
    return psycopg.connect(get_settings().database_url, prepare_threshold=None)


def to_vector_literal(vector: list[float]) -> str:
    """pgvector accepts vectors written as text like '[0.1,0.2,...]'."""
    return "[" + ",".join(f"{x:.7f}" for x in vector) + "]"


SCHEMA_SQL = """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS policy_chunks (
    id            TEXT PRIMARY KEY,
    doc_id        TEXT NOT NULL,
    doc_title     TEXT NOT NULL,
    section       TEXT NOT NULL,
    plans         TEXT[] NOT NULL,
    content       TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    embedding     VECTOR({dim}) NOT NULL,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def init_schema(conn: psycopg.Connection, dim: int) -> None:
    conn.execute(SCHEMA_SQL.format(dim=dim))
    conn.commit()
