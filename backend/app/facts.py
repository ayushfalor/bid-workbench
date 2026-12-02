"""Tender facts as rows (D-015): one per fact per Reader run, written by the worker, read by the API.

The Reader's JSON result stays as the audit log of what one run returned. The table is the
queryable store: which run found a fact, on which page, with which quote, verified or not. A new
Reader run adds rows; nothing is edited.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, select

from .db import SessionLocal
from .models import Document, Run, TenderFactRow

log = logging.getLogger(__name__)
FACT_KEYS = ("field", "value", "unit", "clause", "pdf_page", "printed_page", "quote", "verified", "source")


def _row(run_id: Any, document_id: Any, fact: dict[str, Any], unusual: bool) -> TenderFactRow:
    return TenderFactRow(
        run_id=run_id,
        document_id=document_id,
        field=str(fact.get("field", "")),
        value=fact.get("value"),
        unit=str(fact.get("unit", "")),
        clause=str(fact.get("clause", "")),
        pdf_page=fact.get("pdf_page"),
        printed_page=fact.get("printed_page"),
        quote=str(fact.get("quote", "")),
        verified=bool(fact.get("verified", False)),
        source=str(fact.get("source", "rule")),
        unusual=unusual,
        meaning=fact.get("meaning"),
    )


def store_facts(run_id: Any, document_id: Any, result: dict[str, Any]) -> int:
    """Rows for one finished Reader run on a tender. Idempotent per run."""
    if result.get("kind") != "tender" or not result.get("facts"):
        return 0
    with SessionLocal() as s:
        if s.scalar(select(func.count()).select_from(TenderFactRow).where(TenderFactRow.run_id == run_id)):
            return 0
        rows = [_row(run_id, document_id, f, False) for f in result["facts"]]
        rows += [_row(run_id, document_id, c, True) for c in result.get("unusual_clauses", [])]
        s.add_all(rows)
        s.commit()
        return len(rows)


def backfill_from_runs() -> int:
    """Rows for every finished Reader run on a tender that has none yet (a database from before D-015)."""
    with SessionLocal() as s:
        runs = s.execute(
            select(Run.id, Run.document_id, Run.result)
            .join(Document, Document.id == Run.document_id)
            .where(Run.kind == "reader", Run.status == "succeeded", Document.kind == "tender")
        ).all()
    added = sum(store_facts(run_id, doc_id, result or {}) for run_id, doc_id, result in runs)
    if added:
        log.info("Backfilled %d tender fact row(s) from stored Reader runs", added)
    return added


def latest_fact_rows(document_id: Any | None = None) -> list[TenderFactRow]:
    """The rows of the most recent finished Reader run on the tender."""
    with SessionLocal() as s:
        q = (
            select(Run)
            .join(Document, Document.id == Run.document_id)
            .where(Run.kind == "reader", Run.status == "succeeded", Document.kind == "tender")
        )
        if document_id is not None:
            q = q.where(Run.document_id == document_id)
        for run in s.scalars(q.order_by(Run.finished_at.desc()).limit(5)):
            rows = list(
                s.scalars(select(TenderFactRow).where(TenderFactRow.run_id == run.id).order_by(TenderFactRow.id))
            )
            if rows:
                return rows
        return []


def as_dict(row: TenderFactRow) -> dict[str, Any]:
    out = {k: getattr(row, k) for k in FACT_KEYS}
    out.update(id=row.id, run_id=str(row.run_id), unusual=row.unusual, meaning=row.meaning, confirmed=row.confirmed)
    return out


def set_confirmed(fact_id: int, confirmed: bool) -> TenderFactRow | None:
    """A person signs a fact off, or takes the signature back (D-017). The fact itself is untouched."""
    from datetime import UTC, datetime

    with SessionLocal() as s:
        row = s.get(TenderFactRow, fact_id)
        if row is None:
            return None
        row.confirmed = confirmed
        row.confirmed_at = datetime.now(UTC) if confirmed else None
        s.commit()
        s.refresh(row)
        return row
