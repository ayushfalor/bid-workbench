"""Input uncertainty inside the Monte Carlo (D-020): the Brief's Risk card and the War Room's band."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import maps
from ..config import get_settings
from ..core.risk import DEFAULT_RANGES, P_HURDLE, risk_report
from ..core.simulate import win_matrix
from ..files import document_path
from .deps import latest_run, latest_snapshot, workbook_document

router = APIRouter(prefix="/api/workbooks", tags=["risk"])
_cache: dict[str, dict[str, Any]] = {}
_CACHE_LIMIT = 32


class RiskIn(BaseModel):
    ranges: dict[str, tuple[float, float]] = Field(
        default_factory=dict, description="role -> (low, high) a person set; roles left out use the defaults (A-29)"
    )


def _report(document_id: uuid.UUID, body: RiskIn) -> dict[str, Any]:
    doc = workbook_document(document_id)
    engine = latest_run("engine", doc.id)
    result = (engine or {}).get("result") or {}
    if not result.get("ladder"):
        raise HTTPException(409, "No priced model yet; the Engine has to run first")
    m = maps.map_for(doc.id, document_path(doc))
    if m.status != "confirmed":
        raise HTTPException(409, "The model's reading is not confirmed yet; see Setup")
    key = hashlib.sha256(
        json.dumps(
            [str(engine["id"]), m.sha256, sorted(body.ranges.items()), [r.cell for r in m.roles]], default=str
        ).encode()
    ).hexdigest()
    if key in _cache:
        return _cache[key]
    snapshot = latest_snapshot(str(result.get("regime") or "almm_40"))
    tariffs = [p["tariff"] for p in result["ladder"]]
    wins = win_matrix(snapshot, tariffs, float(result.get("our_mw", 200))) if snapshot else None
    out = risk_report(
        document_path(doc), m, result, {k: tuple(v) for k, v in body.ranges.items()}, wins, get_settings().sim_seed
    )
    out["engine_run_id"] = str(engine["id"])
    out["defaults"] = {k: {"kind": kind, "amount": amount} for k, (kind, amount) in DEFAULT_RANGES.items()}
    out["confidence"] = P_HURDLE
    if len(_cache) >= _CACHE_LIMIT:
        _cache.pop(next(iter(_cache)))
    _cache[key] = out
    return out


@router.get("/{document_id}/risk")
def get_risk(document_id: uuid.UUID):
    """With the default ranges: the chance the model clears the hurdle at every price, the IRR band,
    the risk-aware walk-away beside the board's, and which inputs are held fixed because the map is unsure."""
    return _report(document_id, RiskIn())


@router.post("/{document_id}/risk")
def post_risk(document_id: uuid.UUID, body: RiskIn):
    """The same with a person's own ranges for some inputs. Nothing is stored; the Engine's numbers stand."""
    return _report(document_id, body)
