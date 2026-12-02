"""Small, idempotent schema steps for databases created by an older version (no migration tool, D-014).

create_all makes missing tables but never adds columns to a table that exists. Each step here
is safe to run on every start.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Connection

STEPS = (
    "ALTER TABLE tender_facts ADD COLUMN IF NOT EXISTS confirmed BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE tender_facts ADD COLUMN IF NOT EXISTS confirmed_at TIMESTAMPTZ",
    "ALTER TABLE model_maps ADD COLUMN IF NOT EXISTS probe JSONB",
)


def add_columns(conn: Connection) -> None:
    for step in STEPS:
        conn.execute(text(step))
