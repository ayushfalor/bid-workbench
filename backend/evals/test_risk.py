"""Input uncertainty in the Monte Carlo (D-020): ranges only for inputs the map is sure about, slopes
measured in the model's own arithmetic, a surface that is checked against exact recalculation, and a
hurdle probability that rises with price."""

from __future__ import annotations

import time
from itertools import pairwise

import numpy as np
import pytest


@pytest.fixture(scope="module")
def sample_map(samples):
    from app.core.role_map import propose_map

    return propose_map(str(samples / "bid_model.xlsx"))


@pytest.fixture(scope="module")
def engine_result(samples, bid_engine):
    """A stand-in for the Engine agent's stored result: the curve and a ladder over the same grid."""
    from app.core.history_reader import read_history
    from app.core.rival_model import build_snapshot
    from app.core.simulate import price_ladder, recommend

    rows = []
    for i in range(17):
        t = round(2.0 + i * 0.05, 2)
        v = bid_engine.evaluate({"Tariff": t}, ["Returns!C8", "Returns!C10"])
        rows.append({"tariff": t, "equity_irr": v["Returns!C8"], "min_dscr": v["Returns!C10"]})
    snapshot = build_snapshot(read_history(str(samples / "auction_history.xlsx")), "almm_40", seed=42)
    ladder = price_ladder(snapshot, rows)
    from dataclasses import asdict

    rec = recommend(ladder, hurdle_tariff=2.6039, dscr_tariff=2.07)
    return {
        "curve": rows,
        "ladder": [asdict(p) for p in ladder],
        "hurdle": 0.14,
        "recommendation": asdict(rec),
    }, snapshot


def test_ranges_follow_the_map_and_the_cells_own_units(samples, sample_map):
    from app.core.risk import DEFAULT_RANGES, ranges_for

    values = {
        r.cell: {"Inputs!C21": 9.25, "Inputs!C8": 0.31, "Inputs!C28": 0.0025}.get(r.cell, 1.0)
        for r in sample_map.roles
        if r.cell
    }
    ranges = {r.role: r for r in ranges_for(sample_map, values)}
    assert set(ranges) <= set(DEFAULT_RANGES)
    assert ranges["interest_rate"].low == pytest.approx(8.75) and ranges["interest_rate"].high == pytest.approx(9.75)
    assert ranges["cuf"].low == pytest.approx(0.295) and ranges["cuf"].high == pytest.approx(0.325)
    assert "insurance" not in ranges, "nothing reads the sample's insurance cell, so the map is not sure of it"
    user = ranges_for(sample_map, values, {"cuf": (0.28, 0.30)})
    assert next(r for r in user if r.role == "cuf").source == "user"


def test_slopes_have_the_signs_the_model_implies(samples, sample_map):
    from app.core.risk import measure, ranges_for

    values = {"Inputs!C21": 9.25, "Inputs!C8": 0.31, "Capex!D5": 145.0, "Inputs!C26": 7.0, "Inputs!C20": 0.7}
    ranges = measure(str(samples / "bid_model.xlsx"), ranges_for(sample_map, values), "Returns!C8")
    slope = {r.role: r.slope for r in ranges}
    assert slope["cuf"] > 0 and slope["interest_rate"] < 0 and slope["module_price"] < 0 and slope["om_cost"] < 0


def test_the_surface_is_checked_against_exact_recalculation(samples, sample_map):
    from app.core.risk import measure, ranges_for, surface_error

    path = str(samples / "bid_model.xlsx")
    values = {"Inputs!C21": 9.25, "Inputs!C8": 0.31, "Capex!D5": 145.0, "Inputs!C26": 7.0, "Inputs!C20": 0.7}
    ranges = measure(path, ranges_for(sample_map, values), "Returns!C8")
    err = surface_error(path, ranges, "Returns!C8")
    assert err["max_abs_error"] is not None and err["max_abs_error"] < 0.01, err
    assert err["corners"]["all_high"]["exact"] != err["corners"]["all_low"]["exact"]


def test_offsets_are_seeded_and_centred():
    from app.core.risk import InputRange, irr_offsets

    r = InputRange("cuf", "Inputs!C8", "CUF", "", 0.31, 0.295, 0.325, "default", slope=1.0)
    a, b = irr_offsets([r], 5000, 7), irr_offsets([r], 5000, 7)
    assert np.array_equal(a, b) and abs(a.mean()) < 0.001 and 0.005 < a.std() < 0.01


def test_hurdle_probability_rises_with_price_and_the_risk_floor_sits_above_the_point_floor(
    samples, sample_map, engine_result
):
    from app.core.risk import risk_report
    from app.core.simulate import win_matrix

    result, snapshot = engine_result
    t0 = time.perf_counter()
    wins = win_matrix(snapshot, [p["tariff"] for p in result["ladder"]])
    report = risk_report(str(samples / "bid_model.xlsx"), sample_map, result, wins=wins)
    assert time.perf_counter() - t0 < 30 and report["available"]
    p = [r["p_hurdle"] for r in report["by_tariff"]]
    assert all(b >= a - 1e-12 for a, b in pairwise(p))
    assert report["risk_walk_away"] is not None and report["risk_walk_away"] >= report["point_walk_away"] - 1e-9
    near_floor = next(r for r in report["by_tariff"] if abs(r["tariff"] - 2.60) < 0.005)
    assert 0.3 < near_floor["p_hurdle"] < 0.7, "at the point breakeven the hurdle is a coin toss"
    assert all(r["irr_p10"] <= r["irr_p50"] <= r["irr_p90"] for r in report["by_tariff"])
    assert all(
        r["p_win_and_hurdle"] is not None and r["p_win_and_hurdle"] <= min(r["p_hurdle"], 1.0)
        for r in report["by_tariff"]
    )
    assert (
        report["at_entry"]
        and report["fixed"]
        and all(f["role"] in ("insurance",) or f["confidence"] < 0.8 for f in report["fixed"])
    )
    again = risk_report(str(samples / "bid_model.xlsx"), sample_map, result, wins=wins)
    assert again["by_tariff"] == report["by_tariff"], "same inputs, same answer"


@pytest.mark.stack
def test_risk_over_http_with_and_without_a_persons_ranges(api_client):
    doc = next(d for d in api_client.get("/api/documents").json() if d["filename"] == "bid_model.xlsx")
    out = api_client.get(f"/api/workbooks/{doc['id']}/risk").json()
    assert out["available"] and len(out["by_tariff"]) == 81 and out["ranges"] and out["confidence"] == 0.8
    assert out["risk_walk_away"] is not None and out["risk_walk_away"] >= out["point_walk_away"] - 1e-9
    assert out["at_entry"]["p_hurdle"] > 0.5, (
        "the entry bid sits above the floor, so the hurdle is more likely than not"
    )
    assert out["surface"]["max_abs_error"] < 0.05, "the worst corner: every input at its extreme at once"
    assert len(out["ranges"]) >= 8 and all(r["slope"] is not None for r in out["ranges"])
    cuf = next(r for r in out["ranges"] if r["role"] == "cuf")
    wide = api_client.post(
        f"/api/workbooks/{doc['id']}/risk", json={"ranges": {"cuf": [cuf["base"] - 0.05, cuf["base"] + 0.05]}}
    ).json()
    assert next(r for r in wide["ranges"] if r["role"] == "cuf")["source"] == "user"
    at = next(r for r in out["by_tariff"] if abs(r["tariff"] - out["point_walk_away"]) < 0.005)
    at_wide = next(r for r in wide["by_tariff"] if abs(r["tariff"] - out["point_walk_away"]) < 0.005)
    assert at_wide["irr_p90"] - at_wide["irr_p10"] > at["irr_p90"] - at["irr_p10"], "a wider CUF range widens the band"
