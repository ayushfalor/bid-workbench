"""Model maps in the database (D-016): proposed on upload, confirmed by the rules or a person, read by every agent.

A map is a row per extraction: the file's hash, the rules version, the roles with their cells,
evidence, confidence and alternatives, the status and who confirmed it. Rows are write-once; a
confirmation or a new extraction adds a row and the latest one wins. The same file uploaded twice
finds its map by hash, so a confirmed reading is never asked for twice.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select

from .core.role_map import CONFIRM_THRESHOLD, Candidate, ModelMap, apply_overrides, from_dict, propose_map
from .db import SessionLocal
from .models import ModelMapRow, Run

log = logging.getLogger(__name__)


def _row(document_id: Any, m: ModelMap, source: str) -> ModelMapRow:
    data = m.to_dict()
    return ModelMapRow(
        document_id=document_id,
        sha256=m.sha256,
        rules_version=m.rules_version,
        status=m.status,
        confirmed_by=m.confirmed_by,
        source=source,
        roles=data["roles"],
        missing_required=list(m.missing_required),
    )


def _from_row(row: ModelMapRow) -> ModelMap:
    return from_dict(
        {
            "sha256": row.sha256,
            "rules_version": row.rules_version,
            "roles": row.roles,
            "missing_required": row.missing_required or [],
            "status": row.status,
            "confirmed_by": row.confirmed_by,
        }
    )


def llm_proposals(path: str) -> dict[str, list[Candidate]]:
    """A model's proposals for the roles, only with a key; scored by the same verifier. See core.map_llm."""
    from .core.map_llm import propose_with_model

    try:
        return propose_with_model(path)
    except Exception as exc:  # the model being unavailable must never stop an upload
        log.warning("Model proposals skipped: %s", exc)
        return {}


def propose_and_save(document_id: Any, path: str) -> ModelMap:
    """Extract a map for this file (rules, plus the model's proposals when a key is present) and store it."""
    extra = llm_proposals(path)
    m = propose_map(path, extra)
    with SessionLocal() as s:
        s.add(_row(document_id, m, "rules+llm" if extra else "rules"))
        s.commit()
    return m


def latest_map(document_id: Any) -> ModelMap | None:
    with SessionLocal() as s:
        row = s.scalars(
            select(ModelMapRow).where(ModelMapRow.document_id == document_id).order_by(ModelMapRow.id.desc()).limit(1)
        ).first()
        return _from_row(row) if row else None


def map_for(document_id: Any, path: str) -> ModelMap:
    """The latest map, or a fresh extraction when none has been stored yet."""
    return latest_map(document_id) or propose_and_save(document_id, path)


def confirm(document_id: Any, path: str, overrides: dict[str, str]) -> ModelMap:
    """A person's picks become a new, confirmed row. The agents that depend on the map are queued."""
    current = map_for(document_id, path)
    m = apply_overrides(current, overrides, path)
    with SessionLocal() as s:
        s.add(_row(document_id, m, "user"))
        s.commit()
    return m


def queue_agents(document_id: Any) -> list[str]:
    """Auditor then Engine for this model, unless one of each is already waiting."""
    with SessionLocal() as s:
        waiting = set(
            s.scalars(
                select(Run.kind).where(
                    Run.document_id == document_id,
                    Run.status.in_(("queued", "running")),
                    Run.kind.in_(("auditor", "engine")),
                )
            )
        )
        queued = []
        for kind in ("auditor", "engine"):
            if kind in waiting:
                continue
            run = Run(kind=kind, document_id=document_id, params={"reason": "map confirmed"})
            s.add(run)
            s.flush()
            queued.append(str(run.id))
        s.commit()
        return queued


def confident_cells(document_id: Any | None, path: str) -> dict[str, str]:
    """Role -> cell for every role the map is sure about or a person confirmed; what-ifs read this."""
    if document_id is None:
        return {}
    m = latest_map(document_id)
    if m is None:
        return {}
    return {r.role: r.cell for r in m.roles if r.cell and (r.confidence >= CONFIRM_THRESHOLD or r.source == "user")}


def anchor_cells(document_id: Any | None, path: str) -> dict[str, str | None] | None:
    """The four cells the Auditor and the Engine need, from the map; None when there is no map to read."""
    if document_id is None:
        return None
    m = latest_map(document_id)
    if m is None or m.status != "confirmed":
        return None
    cells = m.cells()
    return {k: cells.get(k) for k in ("tariff", "equity_irr", "min_dscr", "hurdle")}
