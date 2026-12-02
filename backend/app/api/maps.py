"""How the app reads a bid model: the map, its evidence, and a person's confirmation (D-016)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException

from .. import maps
from ..core.role_map import CONFIRM_THRESHOLD
from ..files import document_path
from ..schemas import MapConfirmIn, MapOut
from .deps import workbook_document

router = APIRouter(prefix="/api/workbooks", tags=["map"])


def _out(document_id: uuid.UUID, m, queued: list[str] | None = None) -> MapOut:
    data = m.to_dict()
    return MapOut(
        probe=m.probe,
        quality=maps.quality(document_id, m),
        document_id=document_id,
        sha256=m.sha256,
        rules_version=m.rules_version,
        status=m.status,
        confirmed_by=m.confirmed_by,
        threshold=CONFIRM_THRESHOLD,
        roles=data["roles"],
        missing_required=list(m.missing_required),
        queued=queued or [],
    )


@router.get("/{document_id}/map", response_model=MapOut)
def get_map(document_id: uuid.UUID):
    """The latest map for this model: every role's cell, evidence, confidence and alternatives."""
    doc = workbook_document(document_id)
    return _out(doc.id, maps.map_for(doc.id, document_path(doc)))


@router.post("/{document_id}/map/propose", response_model=MapOut)
def propose(document_id: uuid.UUID):
    """Extract again (for instance after turning on live AI); a new row, the old ones kept."""
    doc = workbook_document(document_id)
    return _out(doc.id, maps.propose_and_save(doc.id, document_path(doc)))


@router.post("/{document_id}/map/confirm", response_model=MapOut)
def confirm(document_id: uuid.UUID, body: MapConfirmIn):
    """A person confirms the reading, with any overrides; the Auditor and the Engine are then queued."""
    doc = workbook_document(document_id)
    try:
        m = maps.confirm(doc.id, document_path(doc), body.overrides)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if m.status != "confirmed":
        raise HTTPException(422, f"Still missing: {', '.join(m.missing_required)}")
    return _out(doc.id, m, maps.queue_agents(doc.id))
