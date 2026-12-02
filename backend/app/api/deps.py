from __future__ import annotations

import re
import uuid
from dataclasses import asdict

from fastapi import HTTPException
from sqlalchemy import select

from ..core.contracts import RivalProfile, RivalSnapshot
from ..core.excel_engine import WorkbookEngine, get_engine
from ..core.tender_extract import extract_facts
from ..db import SessionLocal
from ..facts import as_dict, latest_fact_rows
from ..files import document_path
from ..models import Document, Run


def load_document(document_id: uuid.UUID) -> Document:
    with SessionLocal() as s:
        doc = s.get(Document, document_id)
        if doc is None:
            raise HTTPException(404, f"Document {document_id} not found")
        return doc


def workbook_engine(document_id: uuid.UUID) -> WorkbookEngine:
    doc = load_document(document_id)
    if doc.kind not in ("workbook", "history"):
        raise HTTPException(400, f"Document {document_id} is a {doc.kind}, not a workbook")
    return get_engine(document_path(doc))


def latest_run(kind: str, document_id: uuid.UUID | None = None, base_only: bool = True) -> dict | None:
    """The most recent finished run of this kind, as a plain dict, or None.

    A what-if reruns the engine with overrides. Those runs belong to their scenario; the Brief
    and the War Room's base line must come from a run without overrides, so by default they
    are skipped.
    """
    with SessionLocal() as session:
        q = select(Run).where(Run.kind == kind, Run.status == "succeeded")
        if document_id is not None:
            q = q.where(Run.document_id == document_id)
        for run in session.scalars(q.order_by(Run.finished_at.desc()).limit(50)):
            params = run.params or {}
            custom = "scenario_id" in params or params.get("overrides") or any(k in params for k in CUSTOM_GRID)
            if base_only and custom:
                continue  # a what-if, or a run on its own price grid, is not the base line
            return {"id": run.id, "result": run.result or {}, "finished_at": run.finished_at}
        return None


_facts_by_hash: dict[str, list[dict]] = {}
CUSTOM_GRID = ("start", "stop", "step", "variable", "irr_cell", "dscr_cell")  # params that make a run not the base


def latest_tender_facts() -> list[dict]:
    """Facts of the most recent finished Reader run on the tender, from the tender_facts table (D-015).

    A database from before the table has them in the run's JSON; a tender whose Reader has not
    finished is read from the file itself: the rule pass needs no key and takes about a second,
    and the result is kept per file hash so polling screens do not reopen the PDF.
    """
    rows = [as_dict(r) for r in latest_fact_rows() if not r.unusual]
    if rows:
        return rows
    with SessionLocal() as session:
        tender = session.scalars(select(Document).where(Document.kind == "tender").limit(1)).first()
        if tender is None:
            return []
        run = session.scalars(
            select(Run)
            .where(Run.kind == "reader", Run.document_id == tender.id, Run.status == "succeeded")
            .order_by(Run.finished_at.desc())
            .limit(1)
        ).first()
        facts = list((run.result or {}).get("facts", [])) if run else []
        if facts:
            return facts
        if tender.sha256 not in _facts_by_hash:
            _facts_by_hash[tender.sha256] = [asdict(f) for f in extract_facts(document_path(tender))]
        return _facts_by_hash[tender.sha256]


def workbook_document(document_id: uuid.UUID | None) -> Document:
    """The bid model to work on: the one asked for, or the first one uploaded."""
    if document_id is not None:
        doc = load_document(document_id)
        if doc.kind != "workbook":
            raise HTTPException(400, f"Document {document_id} is a {doc.kind}, not a bid model")
        return doc
    with SessionLocal() as s:
        doc = s.scalars(select(Document).where(Document.kind == "workbook").order_by(Document.created_at)).first()
        if doc is None:
            raise HTTPException(404, "No bid model uploaded yet")
        return doc


def latest_snapshot(regime: str) -> RivalSnapshot | None:
    """The frozen rival beliefs for one regime, from the latest finished Rival run."""
    stored = (((latest_run("rival") or {}).get("result") or {}).get("snapshots") or {}).get(regime)
    if not stored:
        return None
    return RivalSnapshot(**{**stored, "profiles": [RivalProfile(**p) for p in stored["profiles"]]})


def latest_failure(kind: str, document_id: uuid.UUID | None = None) -> str | None:
    """The first line of the most recent failed run's error, when no run of this kind has succeeded since."""
    with SessionLocal() as session:
        q = select(Run).where(Run.kind == kind, Run.status.in_(("succeeded", "failed")))
        if document_id is not None:
            q = q.where(Run.document_id == document_id)
        run = session.scalars(q.order_by(Run.finished_at.desc()).limit(1)).first()
        if run is None or run.status != "failed":
            return None
        return re.sub(r"^\w+Error: ", "", (run.error or "failed").splitlines()[0])
