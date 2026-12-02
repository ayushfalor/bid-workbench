"""Input uncertainty inside the Monte Carlo (D-020): the map's inputs carry ranges, equity IRR at a
price becomes a distribution, and the walk-away gets a confidence beside it.

The auction side was already random; our own economics were one number. Now every input the map
is sure about gets a range (A-29 defaults, editable), the model's own sensitivity to each is
measured by recalculation, and a first-order response surface turns a draw of inputs into equity
IRR at every tariff without recalculating the workbook per draw. Two exact corner recalculations
report how far the surface sits from the model. The board's point walk-away is untouched; beside
it stands the lowest price where the model clears the hurdle with P_HURDLE confidence (A-30).
An input the map is not sure about is held fixed, and the report says so.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, replace
from typing import Any

import numpy as np

from .excel_engine import get_engine
from .role_map import CONFIRM_THRESHOLD, ModelMap

P_HURDLE = 0.8  # A-30: the walk-away with a confidence
SD_PER_HALF_RANGE = 0.5  # a draw sits within ±range about 95% of the time
DEFAULT_RANGES: dict[str, tuple[str, float]] = {  # A-29: how far each input may stray from the model's number
    "cuf": ("abs", 0.015),
    "capex_per_mw": ("rel", 0.05),
    "module_price": ("rel", 0.10),
    "interest_rate": ("pct_points", 0.5),
    "om_cost": ("rel", 0.10),
    "om_escalation": ("abs", 0.01),
    "degradation": ("abs", 0.002),
    "losses": ("abs", 0.01),
    "debt_share": ("abs", 0.05),
    "loan_tenor_years": ("abs", 1.0),
    "insurance": ("abs", 0.001),
    "dc_ac_ratio": ("abs", 0.05),
}


@dataclass(frozen=True)
class InputRange:
    role: str
    cell: str
    label: str
    unit: str
    base: float
    low: float
    high: float
    source: str  # default | user
    slope: float | None = None  # change in equity IRR per unit of this input, at the base tariff


@dataclass(frozen=True)
class RiskRow:
    tariff: float
    p_hurdle: float  # chance the model clears the hurdle at this price
    irr_p10: float
    irr_p50: float
    irr_p90: float
    p_win_and_hurdle: float | None  # chance of winning something and clearing the hurdle, same draws


def _half_width(kind: str, amount: float, base: float) -> float:
    if kind == "rel":
        return abs(base) * amount
    if kind == "pct_points":  # 0.5 points is 0.5 on a 9.25 cell and 0.005 on a 0.0925 cell
        return amount if abs(base) > 1 else amount / 100
    return amount


def ranges_for(
    m: ModelMap, values: dict[str, float], overrides: dict[str, tuple[float, float]] | None = None
) -> list[InputRange]:
    """A range per input the map is sure about (or a person confirmed), from the defaults or a person's own."""
    out: list[InputRange] = []
    for r in m.roles:
        if not r.cell or r.cell not in values:
            continue
        sure = r.confidence >= CONFIRM_THRESHOLD or r.source == "user"
        chosen = (overrides or {}).get(r.role)
        if not sure or (chosen is None and r.role not in DEFAULT_RANGES):
            continue
        base = values[r.cell]
        if chosen is not None:
            low, high, source = float(min(chosen)), float(max(chosen)), "user"
        else:
            kind, amount = DEFAULT_RANGES[r.role]
            half = _half_width(kind, amount, base)
            low, high, source = base - half, base + half, "default"
        if high > low:
            out.append(InputRange(r.role, r.cell, r.label, r.unit, base, _tidy(low), _tidy(high), source))
    return out


def _tidy(x: float) -> float:
    """Six significant figures: 1.35, not 1.3499999999, in the boxes a person edits."""
    return float(f"{x:.6g}")


def fixed_inputs(m: ModelMap) -> list[dict[str, Any]]:
    """Inputs with a default range the map is not sure about: held at the model's number, and said so."""
    return [
        {"role": r.role, "title": r.title, "cell": r.cell, "confidence": r.confidence}
        for r in m.roles
        if r.role in DEFAULT_RANGES and not (r.cell and (r.confidence >= CONFIRM_THRESHOLD or r.source == "user"))
    ]


def _irr(eng, overrides: dict[str, float], irr_cell: str) -> float | None:
    got = eng.evaluate(overrides, [irr_cell]).get(eng.normalize_ref(irr_cell))
    return float(got) if isinstance(got, (int, float)) and not isinstance(got, bool) else None


def measure(path: str, ranges: list[InputRange], irr_cell: str) -> list[InputRange]:
    """Each input's slope by central difference across its own range, in the model's arithmetic."""
    eng = get_engine(path)
    out = []
    for r in ranges:
        hi, lo = _irr(eng, {r.cell: r.high}, irr_cell), _irr(eng, {r.cell: r.low}, irr_cell)
        slope = None if hi is None or lo is None else (hi - lo) / (r.high - r.low)
        out.append(replace(r, slope=slope))
    return out


def surface_error(path: str, ranges: list[InputRange], irr_cell: str) -> dict[str, Any]:
    """How far the first-order surface sits from exact recalculation at the two extreme corners."""
    eng = get_engine(path)
    base = _irr(eng, {}, irr_cell)
    corners = {}
    for name, pick in (("all_high", lambda r: r.high), ("all_low", lambda r: r.low)):
        exact = _irr(eng, {r.cell: pick(r) for r in ranges}, irr_cell)
        linear = None if base is None else base + sum((r.slope or 0.0) * (pick(r) - r.base) for r in ranges)
        corners[name] = {
            "exact": exact,
            "surface": linear,
            "error": None if exact is None or linear is None else linear - exact,
        }
    errors = [abs(c["error"]) for c in corners.values() if c["error"] is not None]
    return {"base_irr": base, "corners": corners, "max_abs_error": max(errors) if errors else None}


def irr_offsets(ranges: list[InputRange], n_draws: int, seed: int) -> np.ndarray:
    """One equity-IRR offset per simulated auction: the sum of each input's draw times its slope.
    Draws are normal with half the half-range as standard deviation, so ±range is about 95%."""
    rng = np.random.default_rng(seed)
    offsets = np.zeros(n_draws)
    for r in ranges:
        if r.slope is None:
            continue
        sd = (r.high - r.low) / 2 * SD_PER_HALF_RANGE
        offsets += r.slope * rng.normal(0.0, sd, n_draws)
    return offsets


def risk_by_tariff(
    tariffs: list[float],
    irr_at: list[float],
    offsets: np.ndarray,
    hurdle: float,
    wins: np.ndarray | None = None,
) -> list[RiskRow]:
    """At every price: the chance the model clears the hurdle, the IRR band, and the joint chance with winning."""
    rows = []
    for i, (t, irr) in enumerate(zip(tariffs, irr_at, strict=True)):
        draws = irr + offsets
        clears = draws >= hurdle
        joint = float((clears & wins[i]).mean()) if wins is not None else None
        p10, p50, p90 = (float(x) for x in np.percentile(draws, (10, 50, 90)))
        rows.append(RiskRow(t, float(clears.mean()), p10, p50, p90, joint))
    return rows


def risk_walk_away(rows: list[RiskRow], confidence: float = P_HURDLE) -> float | None:
    """The lowest price where the model clears the hurdle with the asked confidence; None if never."""
    return next((r.tariff for r in rows if r.p_hurdle >= confidence), None)


def _grid(curve: list[dict[str, Any]], tariffs: list[float]) -> list[float]:
    xs = [c["tariff"] for c in curve if isinstance(c.get("equity_irr"), (int, float))]
    ys = [c["equity_irr"] for c in curve if isinstance(c.get("equity_irr"), (int, float))]
    return [float(v) for v in np.interp(tariffs, xs, ys)]


def risk_report(
    path: str,
    m: ModelMap,
    engine_result: dict[str, Any],
    overrides: dict[str, tuple[float, float]] | None = None,
    wins: np.ndarray | None = None,
    seed: int = 42,
    n_draws: int = 5000,
) -> dict[str, Any]:
    """Everything the Brief's Risk card and the War Room's band need, from the map and one Engine result."""
    cells = m.cells()
    irr_cell, tariff_cell = cells.get("equity_irr"), cells.get("tariff")
    ladder = engine_result.get("ladder") or []
    hurdle = float(engine_result.get("hurdle", 0.14))
    if not irr_cell or not ladder or not engine_result.get("curve"):
        return {"available": False, "why": "needs a confirmed map and a priced model"}
    eng = get_engine(path)
    wanted = [r.cell for r in m.roles if r.cell and (r.role in DEFAULT_RANGES or (overrides or {}).get(r.role))]
    got = eng.evaluate({}, wanted) if wanted else {}
    values = {
        c: float(got[eng.normalize_ref(c)]) for c in wanted if isinstance(got.get(eng.normalize_ref(c)), (int, float))
    }
    ranges = measure(path, ranges_for(m, values, overrides), irr_cell)
    offsets = irr_offsets(ranges, n_draws, seed)
    known = [c["tariff"] for c in engine_result["curve"] if isinstance(c.get("equity_irr"), (int, float))]
    covered = [i for i, p in enumerate(ladder) if min(known) - 1e-9 <= p["tariff"] <= max(known) + 1e-9]
    tariffs = [ladder[i]["tariff"] for i in covered]  # the surface rests on the curve; outside it we say nothing
    rows = risk_by_tariff(
        tariffs, _grid(engine_result["curve"], tariffs), offsets, hurdle, None if wins is None else wins[covered]
    )
    rec = engine_result.get("recommendation") or {}
    at = {
        k: next((r for r in rows if abs(r.tariff - rec[k]) < 0.005), None)
        for k in ("entry_bid", "walk_away")
        if rec.get(k) is not None
    }
    return {
        "available": True,
        "hurdle": hurdle,
        "confidence": P_HURDLE,
        "ranges": [asdict(r) for r in ranges],
        "fixed": fixed_inputs(m),
        "surface": surface_error(path, ranges, irr_cell),
        "by_tariff": [asdict(r) for r in rows],
        "risk_walk_away": risk_walk_away(rows),
        "point_walk_away": rec.get("walk_away"),
        "at_entry": asdict(at["entry_bid"]) if at.get("entry_bid") else None,
        "at_walk_away": asdict(at["walk_away"]) if at.get("walk_away") else None,
        "draws": n_draws,
        "seed": seed,
        "tariff_cell": tariff_cell,
        "fingerprint": hashlib.sha256(repr([(r.role, r.low, r.high) for r in ranges]).encode()).hexdigest()[:12],
    }
