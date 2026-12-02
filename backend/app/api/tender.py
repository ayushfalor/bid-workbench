"""The tender in plain words: short sections from verified facts, and what each unusual clause means."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from ..agents import tender_path
from ..core.tender_extract import unusual_clauses
from ..core.tender_plain import explain, plain_summary
from ..db import SessionLocal
from ..facts import as_dict, latest_fact_rows, set_confirmed
from ..models import Document
from .deps import latest_tender_facts

router = APIRouter(prefix="/api/tender", tags=["tender"])

_unusual_by_hash: dict[str, list[dict]] = {}


def _unusual() -> list[dict]:
    """The unusual clauses: from the tender_facts rows when a Reader run wrote them, else read now."""
    rows = [as_dict(r) for r in latest_fact_rows() if r.unusual]
    if rows:
        return rows
    with SessionLocal() as s:
        sha = s.scalars(select(Document.sha256).where(Document.kind == "tender").limit(1)).first()
    if sha is None:
        return []
    if sha not in _unusual_by_hash:
        path = tender_path()
        found = unusual_clauses(path) if path else []
        _unusual_by_hash[sha] = [{**asdict(f), "meaning": explain(asdict(f))} for f in found]
    return _unusual_by_hash[sha]


@router.get("/plain")
def plain():
    facts = latest_tender_facts()
    return {"sections": plain_summary(facts), "unusual": _unusual(), "facts": len(facts)}


@router.get("/facts")
def facts():
    """Every fact of the latest Reader run as rows: field, value, clause, page, quote, verified, which run."""
    rows = [as_dict(r) for r in latest_fact_rows()]
    return {"facts": rows, "count": len(rows), "runs": sorted({r["run_id"] for r in rows})}


class FactConfirmIn(BaseModel):
    confirmed: bool = True


@router.post("/facts/{fact_id}/confirm")
def confirm_fact(fact_id: int, body: FactConfirmIn):
    """A person signs a fact off (or takes it back). Numbers never change; only the sign-off does."""
    row = set_confirmed(fact_id, body.confirmed)
    if row is None:
        raise HTTPException(404, "Fact not found")
    return as_dict(row)
