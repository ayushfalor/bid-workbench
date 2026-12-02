"""Phase 1 gate: the Auditor understands the model and prices what is wrong."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.phase(1)
EXPECTED = json.loads((Path(__file__).parent / "expected" / "bid_model.json").read_text())
FACTS = json.loads((Path(__file__).parent / "expected" / "tender_facts.json").read_text())["facts"]
RANK = {"info": 0, "low": 1, "medium": 2, "high": 3}
IMPACTS = {k: v for k, v in EXPECTED["auditor_impacts"].items() if not k.startswith("_")}
IMPACT_TOL = EXPECTED["auditor_impacts"]["_tolerance"]


@pytest.fixture(scope="module")
def findings(samples):
    from app.core.audit import audit_workbook

    return audit_workbook(str(samples / "bid_model.xlsx"), tender_facts=FACTS)


@pytest.fixture(scope="module")
def tornado_rows(samples):
    """Computed once: the assertions below all read the same ranking.

    test_tornado_is_fast_enough deliberately does not use this, because it times a real call.
    """
    from app.core.audit import tornado

    return tornado(str(samples / "bid_model.xlsx"), top_n=12)


def _one(findings, key: str):
    """The single finding for an 'id:where' key from the golden file."""
    want_id, where = key.split(":", 1)
    matches = [f for f in findings if f.id == want_id and f.where == where]
    assert len(matches) == 1, f"expected exactly one {key}, got {len(matches)}"
    return matches[0]


# ---------- what it finds ----------


@pytest.mark.parametrize("target", [pytest.param(t, id=f"{t['id']}:{t['where']}") for t in EXPECTED["auditor_targets"]])
def test_auditor_finds(findings, target):
    assert any(f.id == target["id"] and f.where == target["where"] for f in findings)


@pytest.mark.parametrize("target", [pytest.param(t, id=f"{t['id']}:{t['where']}") for t in EXPECTED["auditor_targets"]])
def test_finding_severity_matches_expected(findings, target):
    got = _one(findings, f"{target['id']}:{target['where']}")
    assert got.severity == target["severity"], target["why"]


def test_every_finding_is_explained(findings):
    for f in findings:
        assert f.title and f.evidence and f.severity in {"high", "medium", "low", "info"}
        if f.severity == "high":
            assert f.impact_inr_per_kwh is not None and f.fix, f.id


def test_cosmetic_input_is_not_confused_with_an_orphan(findings):
    """Inputs!C28 is money nobody charged. Inputs!C13 cannot change anything whatever its value."""
    assert _one(findings, "orphan_input:Inputs!C28").id == "orphan_input"
    assert _one(findings, "cosmetic_input:Inputs!C13").id == "cosmetic_input"
    assert not [f for f in findings if f.id == "orphan_input" and f.where == "Inputs!C13"]
    assert not [f for f in findings if f.id == "cosmetic_input" and f.where == "Inputs!C28"]


@pytest.mark.parametrize("case", [pytest.param(c, id=c["where"]) for c in EXPECTED["not_findings"]])
def test_deliberate_and_benign_cells_are_not_bugs(findings, case):
    """Unused on purpose, or consistent with its own label. Reporting these as problems is noise."""
    worst = [f for f in findings if f.where == case["where"] and RANK[f.severity] > RANK[case["max_severity"]]]
    assert not worst, f"{case['where']}: {case['why']}"


def test_stale_note_is_measured_against_the_live_number(findings):
    note = _one(findings, "stale_note:Returns!C16")
    assert "2.57" in note.evidence
    assert "2.60" in note.evidence or "2.6039" in note.evidence, "say what the number really is"


def test_truncated_range_names_both_ranges_and_both_irrs(findings):
    """It does not move the price. It misreports project IRR, so the evidence has to carry the proof."""
    f = _one(findings, "truncated_range:Returns!C9")
    assert "AA" in f.evidence and "AB" in f.evidence, f.evidence
    assert "11.3" in f.evidence and "11.4" in f.evidence, f.evidence


# ---------- what each finding is worth ----------


@pytest.mark.parametrize("key", sorted(IMPACTS))
def test_known_impacts(findings, key):
    got = _one(findings, key).impact_inr_per_kwh
    assert got is not None, f"{key} must be priced"
    assert got == pytest.approx(IMPACTS[key]["impact"], abs=IMPACT_TOL), IMPACTS[key]["why"]


@pytest.mark.parametrize("key", sorted(EXPECTED["zero_impact_findings"]))
def test_findings_that_cannot_move_the_price_say_so(findings, key):
    got = _one(findings, key).impact_inr_per_kwh
    assert got == 0 or got is None, EXPECTED["zero_impact_findings"][key]["why"]


def test_impact_matches_applying_the_fix(samples, findings):
    """The number has to be what the fix actually does, not a remembered constant.

    Applying one finding's own fix on its own must move the breakeven by exactly its stated impact.
    """
    from app.core.audit import breakeven_with_fixes

    path = str(samples / "bid_model.xlsx")
    base = breakeven_with_fixes(path, [])
    priced = [f for f in findings if f.fix and f.impact_inr_per_kwh]
    assert len(priced) >= 4, "at least the two model bugs and the two tender mismatches are priced"
    for f in priced:
        got = breakeven_with_fixes(path, [f.fix])
        assert got - base == pytest.approx(f.impact_inr_per_kwh, abs=IMPACT_TOL), f"{f.id}:{f.where}"


def test_tender_mismatch_impact_cites_its_assumption_and_clauses(findings):
    almm = _one(findings, "tender_mismatch:Capex!D5")
    assert almm.assumptions == ("A-03",), "an impact that rests on an assumed price must cite it"
    assert set(almm.clauses) >= {"3.3", "35.2"}, almm.clauses
    hours = _one(findings, "tender_mismatch:Inputs!C11")
    assert hours.clauses == ("43.9",)
    assert not hours.assumptions, "8766 comes straight from the RfS, nothing is assumed"


# ---------- the corrected breakeven ----------


def test_corrected_breakeven(samples):
    """The golden set includes the 8766 fix, which is a tender fact, so the facts go in."""
    from app.core.audit import corrected_breakeven

    e = EXPECTED["corrected_breakeven"]
    got = corrected_breakeven(str(samples / "bid_model.xlsx"), tender_facts=FACTS)
    assert got == pytest.approx(e["value"], abs=e["tolerance"])


def test_corrected_breakeven_excludes_assumption_backed_fixes(samples, findings):
    """D-011: certain fixes only. The ALMM re-price is worth tens of paise, so this is observable."""
    from app.core.audit import breakeven_with_fixes, corrected_breakeven

    path = str(samples / "bid_model.xlsx")
    almm = _one(findings, "tender_mismatch:Capex!D5")
    assert abs(almm.impact_inr_per_kwh) > 0.30, "the lever we are deliberately leaving out is a big one"
    with_almm = breakeven_with_fixes(path, [f.fix for f in findings if f.fix and f.impact_inr_per_kwh])
    assert abs(corrected_breakeven(path, tender_facts=FACTS) - with_almm) > 0.30


def test_fixes_never_touch_the_file(samples):
    """Every entry point writes to a temp copy, never to what the user uploaded."""
    from app.core.audit import audit_workbook, corrected_breakeven, tornado

    path = samples / "bid_model.xlsx"
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    audit_workbook(str(path), tender_facts=FACTS)
    corrected_breakeven(str(path), tender_facts=FACTS)
    tornado(str(path))
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


# ---------- labels and the tornado ----------


def test_labels_come_from_column_headers_when_the_row_text_is_not_the_name(tornado_rows):
    """Scenarios!D5 sits in the 'Base' row under the 'CUF (AC)' header. The header names it."""
    rows = {r["cell"]: r["label"] for r in tornado_rows}
    for cell, label in EXPECTED["labels"].items():
        if cell.startswith("_"):
            continue
        assert cell in rows, f"{cell} should be a driver"
        assert label.lower() in rows[cell].lower(), f"{cell} labelled {rows[cell]!r}, expected {label!r}"


def test_tornado_ranks_the_drivers(tornado_rows):
    rows = tornado_rows
    assert len(rows) >= 6
    swings = [r["swing"] for r in rows]
    assert swings == sorted(swings, reverse=True)
    assert {"Scenarios!D5", "Inputs!C8"} & {r["cell"] for r in rows[:2]}, "CUF should be a top-2 driver"


def test_tornado_rows_are_labelled_and_live(tornado_rows):
    rows = tornado_rows
    dead = {c["where"] for c in EXPECTED["auditor_targets"] if c["id"] in {"orphan_input", "cosmetic_input"}}
    for r in rows:
        assert r["label"] and r["label"].strip(), r["cell"]
        assert r["cell"] not in dead, f"{r['cell']} changes nothing, it cannot be a driver"
        assert r["swing"] == pytest.approx(abs(r["high"] - r["low"]), abs=1e-9)


def test_tornado_is_fast_enough(samples):
    from app.core.audit import tornado

    t0 = time.perf_counter()
    tornado(str(samples / "bid_model.xlsx"))
    elapsed = time.perf_counter() - t0
    assert elapsed < EXPECTED["tornado_seconds"], f"tornado took {elapsed:.1f}s"


# ---------- a workbook the app has never seen ----------


def test_auditor_on_an_unseen_workbook(bugged_workbook):
    """Different layout, different labels, no cached values, ground truth computed in Python.

    An implementation that remembers the solar sample's cells finds nothing here.
    """
    from app.core.audit import audit_workbook

    path, truth = bugged_workbook
    found = audit_workbook(str(path))
    typed = [f for f in found if f.id == "hardcode_in_formula_row" and f.where == truth["typed_over_cell"]]
    orphan = [f for f in found if f.id == "orphan_input" and f.where == truth["orphan_input_cell"]]
    legacy = [f for f in found if f.id == "legacy_sheet" and f.where == truth["legacy_sheet"]]
    assert typed, f"did not find the number typed over the O&M formula at {truth['typed_over_cell']}"
    assert orphan, f"did not find the unreferenced insurance input at {truth['orphan_input_cell']}"
    assert legacy, f"did not find the hidden legacy sheet {truth['legacy_sheet']}"


def test_unseen_workbook_impacts_match_python_ground_truth(bugged_workbook):
    from app.core.audit import audit_workbook, breakeven_with_fixes

    path, truth = bugged_workbook
    target = truth["target_irr"]
    found = {(f.id, f.where): f for f in audit_workbook(str(path))}
    base = breakeven_with_fixes(str(path), [], target_irr=target)
    assert base == pytest.approx(truth["breakeven"], abs=1e-4)

    for key, want in (
        (("hardcode_in_formula_row", truth["typed_over_cell"]), truth["impact_typed_over"]),
        (("orphan_input", truth["orphan_input_cell"]), truth["impact_insurance"]),
    ):
        f = found[key]
        assert f.impact_inr_per_kwh == pytest.approx(want, abs=1e-3), key
        got = breakeven_with_fixes(str(path), [f.fix], target_irr=target)
        assert got - base == pytest.approx(want, abs=1e-3), key


def test_unseen_workbook_insurance_fix_is_wired_generically(bugged_workbook):
    """The insurance fix has to reach every year of the cost row, found through labels and the
    reference graph, not from a cell address we remembered from the solar sample."""
    from app.core.audit import audit_workbook

    path, truth = bugged_workbook
    orphan = next(f for f in audit_workbook(str(path)) if f.id == "orphan_input")
    assert orphan.fix, "an orphan input that can be priced must carry its fix"
    assert set(orphan.fix.touches) == set(truth["om_row_cells"]), orphan.fix.touches


def test_unseen_workbook_file_is_never_written(bugged_workbook):
    from app.core.audit import audit_workbook, tornado

    path, _ = bugged_workbook
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    audit_workbook(str(path))
    tornado(str(path))
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


# ---------- over HTTP ----------


@pytest.mark.stack
def test_findings_endpoint(api_client):
    """What an external eval suite would hit: findings for the seeded bid model, as JSON."""
    docs = api_client.get("/api/documents").json()
    wb = next(d for d in docs if d["filename"] == "bid_model.xlsx")
    r = api_client.get(f"/api/workbooks/{wb['id']}/findings")
    assert r.status_code == 200, r.text
    body = r.json()
    found = {(f["id"], f["where"]) for f in body["findings"]}
    # Tender mismatches need tender facts, and those arrive with the tender agent in Phase 2.
    model_only = {(t["id"], t["where"]) for t in EXPECTED["auditor_targets"] if t["id"] != "tender_mismatch"}
    assert model_only <= found, sorted(model_only - found)
    assert body["breakeven_as_received"] == pytest.approx(EXPECTED["goal_seek"]["expected"], abs=0.001)
    assert body["corrected_breakeven"] > body["breakeven_as_received"]
    assert all(f["title"] and f["evidence"] for f in body["findings"])


# ---------- Phase 1b: shapes found in other people's workbooks ----------


def test_whole_column_lookup_keeps_its_sheet_alive(whole_column_workbook):
    """A sheet read only by VLOOKUP over whole columns is live, not an abandoned copy.

    Whole-column references create no edges in a graph that expands ranges cell by cell, so the
    sheet looks unreferenced and every number on it looks like an input nobody reads.
    """
    from app.core.audit import audit_workbook
    from app.core.workbook_reader import read_structure

    path, truth = whole_column_workbook
    structure = read_structure(str(path))
    roles = {sheet["name"]: sheet["role"] for sheet in structure["sheets"]}
    assert roles[truth["lookup_sheet"]] == "model", roles

    unread = {cell["cell"] for cell in structure["unreferenced_numbers"]}
    assert not {c for c in unread if c.startswith(f"{truth['lookup_sheet']}!")}, unread

    findings = audit_workbook(str(path), target_irr=truth["target_irr"])
    noise = [f for f in findings if f.where == truth["lookup_sheet"] or f.where.startswith(f"{truth['lookup_sheet']}!")]
    assert not noise, [(f.id, f.where) for f in noise]


def test_whole_column_lookup_still_computes(whole_column_workbook):
    from app.core.patching import engine_for

    path, truth = whole_column_workbook
    engine = engine_for(str(path))
    got = engine.evaluate({}, [truth["equity_irr_cell"]])[truth["equity_irr_cell"]]
    assert got == pytest.approx(truth["equity_irr"], rel=1e-9)


def test_circular_reference_is_found_and_reported(idc_workbook):
    """Interest during construction depends on total capex, which includes it."""
    from app.core.patching import engine_for

    path, truth = idc_workbook
    engine = engine_for(str(path))
    assert engine.cycles, "the IDC loop should be found when the workbook loads"
    found = {cell for cycle in engine.cycles for cell in cycle}
    assert truth["cycle_cells"] <= found, found
    text = " ".join(c["text"] for c in engine.cycle_report)
    assert "depends" in text.lower() and truth["idc_cell"] in text, text


def test_circular_reference_is_solved(idc_workbook):
    from app.core.patching import engine_for

    path, truth = idc_workbook
    engine = engine_for(str(path))
    cells = [truth["total_capex_cell"], truth["idc_cell"], truth["equity_irr_cell"]]
    got = engine.evaluate({}, cells)
    assert got[truth["total_capex_cell"]] == pytest.approx(truth["total_capex"], abs=1e-3)
    assert got[truth["idc_cell"]] == pytest.approx(truth["idc"], abs=1e-3)
    assert got[truth["equity_irr_cell"]] == pytest.approx(truth["equity_irr"], abs=1e-5)


def test_goal_seek_works_through_a_circular_reference(idc_workbook):
    """The loop has to be re-solved at every tariff the solver tries, not solved once."""
    from app.core.audit import breakeven_with_fixes

    path, truth = idc_workbook
    got = breakeven_with_fixes(str(path), [], target_irr=truth["target_irr"])
    assert got == pytest.approx(truth["breakeven"], abs=1e-3)


def test_unsupported_function_is_named_not_guessed(offset_workbook):
    """OFFSET is not implemented. Carry on with the rest, and say which cell cannot be trusted."""
    from app.core.audit import audit_workbook
    from app.core.patching import engine_for

    path, truth = offset_workbook
    engine = engine_for(str(path))
    assert truth["unsupported"] in engine.functions_used
    assert engine.unsupported.get(truth["unsupported"]) == [truth["offset_cell"]], engine.unsupported

    findings = audit_workbook(str(path), target_irr=truth["target_irr"])
    reported = [f for f in findings if f.id == "unsupported_function"]
    assert reported, [f.id for f in findings]
    assert truth["offset_cell"] in reported[0].evidence
    assert truth["unsupported"] in reported[0].title


def test_unsupported_function_does_not_stop_the_rest(offset_workbook):
    """The broken cell is nowhere near the IRR, so the model still prices."""
    from app.core.audit import breakeven_with_fixes

    path, truth = offset_workbook
    got = breakeven_with_fixes(str(path), [], target_irr=truth["target_irr"])
    assert got == pytest.approx(truth["breakeven"], abs=1e-4)


def test_insurance_wires_on_either_sign_convention(positive_costs_workbook):
    """Costs positive, EBITDA = revenue - O&M. The fix must add cost, not take it away."""
    from app.core.audit import audit_workbook, breakeven_with_fixes

    path, truth = positive_costs_workbook
    findings = audit_workbook(str(path), target_irr=truth["target_irr"])
    orphan = [f for f in findings if f.id == "orphan_input" and f.where == truth["orphan_input_cell"]]
    assert orphan, [(f.id, f.where) for f in findings]
    fix = orphan[0].fix
    assert fix, "the insurance fix should be found on this layout too"
    assert set(fix.touches) == set(truth["om_row_cells"]), fix.touches

    got = breakeven_with_fixes(str(path), [fix], target_irr=truth["target_irr"])
    assert got - truth["breakeven"] == pytest.approx(truth["impact_insurance"], abs=1e-3)
    assert orphan[0].impact_inr_per_kwh == pytest.approx(truth["impact_insurance"], abs=1e-3)


def test_typed_over_values_at_both_ends_of_a_row(edge_typed_over_workbook):
    """Three pasted numbers, one of them at the very start of the row and one at the very end."""
    from app.core.audit import audit_workbook, breakeven_with_fixes

    path, truth = edge_typed_over_workbook
    findings = audit_workbook(str(path), target_irr=truth["target_irr"])
    found = sorted(f.where for f in findings if f.id == "hardcode_in_formula_row")
    assert found == sorted(truth["typed_over_cells"]), found

    fixes = [f.fix for f in findings if f.id == "hardcode_in_formula_row" and f.fix]
    got = breakeven_with_fixes(str(path), fixes, target_irr=truth["target_irr"])
    assert got - truth["breakeven"] == pytest.approx(truth["impact_all_fixed"], abs=1e-3)


def test_severity_follows_impact_not_check_type(findings):
    """A paisa or more is high, a tenth of a paisa is medium, less is low; unpriced is medium."""
    from app.core.checks import severity_from

    for f in findings:
        if f.severity == "info":
            continue  # a target to aim at, or a loop we solved: information, not a problem
        assert f.severity == severity_from(f.impact_inr_per_kwh), (f.id, f.where, f.impact_inr_per_kwh)


def test_dynamic_references_hedge_graph_based_findings(dynamic_refs_workbook):
    """INDIRECT on a built string means "nothing reads this" is a guess. Say so, at info."""
    from openpyxl import load_workbook

    from app.core.audit import audit_workbook
    from app.core.checks import dynamic_references

    path, truth = dynamic_refs_workbook
    assert dynamic_references(load_workbook(str(path))) == [truth["dynamic_cell"]]

    findings = audit_workbook(str(path), target_irr=truth["target_irr"])
    hedged = {f.where: f for f in findings if f.id in {"orphan_input", "legacy_sheet", "cosmetic_input"}}
    assert truth["orphan_input_cell"] in hedged and truth["legacy_sheet"] in hedged, sorted(hedged)
    for f in hedged.values():
        assert f.severity == "info", (f.id, f.where, f.severity)
        assert "referenced dynamically" in f.evidence, f.evidence


def test_renamed_labels_are_still_found(renamed_workbook):
    """ "Levellised tariff (Rs/kWh)", "IRR to equity", "Hurdle": same cells, different words."""
    from app.core.workbook_reader import hurdle_for, key_cells

    path, truth = renamed_workbook
    cells = key_cells(str(path))
    assert cells["tariff"] == truth["tariff_cell"], cells
    assert cells["equity_irr"] == truth["equity_irr_cell"], cells
    assert cells["hurdle"] == truth["hurdle_cell"], cells
    assert hurdle_for(str(path)) == pytest.approx(truth["hurdle"])


def test_hurdle_falls_back_to_the_register(wind_workbook):
    """No hurdle anywhere in the workbook, so A-01 applies."""
    from app.core.workbook_reader import DEFAULT_HURDLE, hurdle_for

    path, _ = wind_workbook
    assert hurdle_for(str(path)) == DEFAULT_HURDLE == 0.14


def test_renamed_model_prices_insurance_against_total_investment(renamed_workbook):
    """ "Operating expenses" is found through the tariff, "Total investment" through its own name."""
    from app.core.audit import audit_workbook

    path, truth = renamed_workbook
    findings = audit_workbook(str(path))  # the hurdle comes from the workbook itself
    orphan = [f for f in findings if f.id == "orphan_input" and f.where == truth["orphan_input_cell"]]
    assert orphan and orphan[0].fix, [(f.id, f.where) for f in findings]
    assert set(orphan[0].fix.touches) == set(truth["om_row_cells"])
    assert orphan[0].impact_inr_per_kwh == pytest.approx(truth["impact_insurance"], abs=1e-3)


def test_unrecognised_model_says_what_it_could_not_find(tmp_path):
    """No label we know. The error names the missing cells, and explicit cells unblock it."""
    from openpyxl import Workbook

    from app.core.audit import AuditError, audit_workbook

    path = tmp_path / "nolabels.xlsx"
    book = Workbook()
    ws = book.active
    ws.title = "S"
    ws["A1"], ws["B1"] = "price", 3.0
    ws["A2"], ws["B2"] = "return", "=B1/10-0.2"
    book.save(path)

    with pytest.raises(AuditError) as err:
        audit_workbook(str(path))
    assert "tariff" in str(err.value) and "equity IRR" in str(err.value) and "explicitly" in str(err.value)

    findings = audit_workbook(str(path), cells={"tariff": "S!B1", "equity_irr": "S!B2"}, target_irr=0.12)
    assert isinstance(findings, list)
