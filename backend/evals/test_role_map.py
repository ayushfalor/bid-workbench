"""The model map (D-016): how the app reads a model is extracted with evidence, scored, repeatable, and
confirmable; never a silent guess."""

from __future__ import annotations

import pytest
from openpyxl import Workbook, load_workbook

SAMPLE_ROLES = {
    "tariff": "Inputs!C12",
    "equity_irr": "Returns!C8",
    "min_dscr": "Returns!C10",
    "hurdle": "Returns!C11",
    "capacity_mw": "Inputs!C6",
    "dc_ac_ratio": "Inputs!C7",
    "cuf": "Inputs!C8",
    "degradation": "Inputs!C9",
    "losses": "Inputs!C10",
    "hours_per_year": "Inputs!C11",
    "debt_share": "Inputs!C20",
    "interest_rate": "Inputs!C21",
    "loan_tenor_years": "Inputs!C22",
    "om_cost": "Inputs!C26",
    "om_escalation": "Inputs!C27",
    "insurance": "Inputs!C28",
    "tax_rate": "Inputs!C30",
    "ppa_term_years": "Inputs!C13",
    "module_price": "Capex!D5",
}


@pytest.fixture(scope="module")
def sample_map(samples):
    from app.core.role_map import propose_map

    return propose_map(str(samples / "bid_model.xlsx"))


def test_the_sample_maps_every_role_to_the_right_cell_with_evidence(sample_map):
    got = sample_map.cells()
    wrong = {k: (got.get(k), v) for k, v in SAMPLE_ROLES.items() if got.get(k) != v}
    assert not wrong, wrong
    assert sample_map.status == "confirmed" and sample_map.confirmed_by == "rules"
    for r in sample_map.roles:
        if r.required:
            assert r.confidence >= 0.8, (r.role, r.confidence, r.evidence)
        assert r.evidence and r.cell, r


def test_scores_come_from_fixed_weights_and_say_why(sample_map):
    from app.core.role_map import CONFIRM_THRESHOLD, RULES_VERSION, WEIGHTS

    tariff = sample_map.get("tariff")
    assert tariff.confidence == 1.0 and any("defined name" in e for e in tariff.evidence)
    irr = sample_map.get("equity_irr")
    assert irr.confidence == pytest.approx(
        WEIGHTS["label_exact"] + WEIGHTS["kind"] + WEIGHTS["range"] + WEIGHTS["shape"], abs=1e-6
    )
    assert any("IRR()" in e for e in irr.evidence) and any("range" in e for e in irr.evidence)
    assert sample_map.rules_version == RULES_VERSION and 0 < CONFIRM_THRESHOLD < 1


def test_the_verifier_ranks_the_right_cell_above_look_alikes(sample_map):
    irr = sample_map.get("equity_irr")
    assert all(a.cell != "Returns!C9" for a in irr.alternatives), (
        "Project IRR never matches: the role's words need 'equity'"
    )
    dscr = sample_map.get("min_dscr")
    assert dscr.cell == "Returns!C10" and any(a.cell == "Returns!C12" for a in dscr.alternatives), (
        "Avg DSCR is the runner-up"
    )
    assert all(a.score < dscr.confidence for a in dscr.alternatives) and not dscr.ambiguous
    assert any("MIN()" in e for e in dscr.evidence)


def test_unseen_layouts_map_their_required_roles(wind_workbook, bugged_workbook, renamed_workbook):
    from app.core.role_map import propose_map

    for path, _truth in (wind_workbook, bugged_workbook, renamed_workbook):
        m = propose_map(str(path))
        assert m.status == "confirmed", (
            path,
            m.status,
            [(r.role, r.confidence, r.evidence) for r in m.roles if r.required],
        )
        assert m.get("tariff").cell and m.get("equity_irr").cell


def test_same_file_same_map(samples):
    from app.core.role_map import propose_map

    a, b = propose_map(str(samples / "bid_model.xlsx")), propose_map(str(samples / "bid_model.xlsx"))
    assert a == b


def test_a_grocery_list_is_refused_with_what_is_missing(tmp_path):
    from app.core.role_map import propose_map

    wb = Workbook()
    ws = wb.active
    ws["A1"], ws["B1"], ws["A2"], ws["B2"] = "Milk", 2, "Total", "=SUM(B1:B1)"
    wb.save(tmp_path / "g.xlsx")
    m = propose_map(str(tmp_path / "g.xlsx"))
    assert m.status == "refused" and m.missing_required == ("Tariff input", "Equity IRR result")


def _unname_tariff(wb):
    """Point every '=Tariff' at the cell itself and drop the defined name, so labels alone must decide."""
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.strip().upper() == "=TARIFF":
                    c.value = "=Inputs!$C$12"
    del wb.defined_names["Tariff"]


def _two_tariffs(samples, live: bool):
    """The sample with a second 'Tariff' input. live: years 14 to 25 read it, so both cells drive the model."""
    from openpyxl.utils import get_column_letter

    wb = load_workbook(samples / "bid_model.xlsx")
    _unname_tariff(wb)
    ws = wb["Inputs"]
    ws["B40"], ws["C40"] = "Tariff (alt)", 2.70
    if live:
        for col in range(17, 29):  # CashFlow Q8:AB8, years 14 to 25
            wb["CashFlow"][f"{get_column_letter(col)}8"] = "=Inputs!$C$40"
    return wb


def _ambiguous_copy(samples, tmp_path):
    path = tmp_path / "ambiguous.xlsx"
    _two_tariffs(samples, live=True).save(path)
    return str(path)


def test_two_equal_matches_need_a_person_and_a_person_settles_it(samples, tmp_path):
    from app.core.role_map import apply_overrides, propose_map

    path = _ambiguous_copy(samples, tmp_path)
    m = propose_map(path)
    tariff = m.get("tariff")
    assert m.status == "proposed" and m.confirmed_by is None
    assert tariff.ambiguous and tariff.confidence < 0.8 and any("close call" in e for e in tariff.evidence)
    assert {tariff.cell, *(a.cell for a in tariff.alternatives)} >= {"Inputs!C12", "Inputs!C40"}

    confirmed = apply_overrides(m, {"tariff": "Inputs!C12"}, path)
    assert confirmed.status == "confirmed" and confirmed.confirmed_by == "user"
    t = confirmed.get("tariff")
    assert (
        t.cell == "Inputs!C12" and t.confidence == 1.0 and t.source == "user" and "confirmed by a person" in t.evidence
    )
    with pytest.raises(ValueError, match="not a number or a formula"):
        apply_overrides(m, {"tariff": "Inputs!Z99"}, path)
    with pytest.raises(ValueError, match="Unknown role"):
        apply_overrides(m, {"colour": "Inputs!C12"}, path)


def test_a_model_proposal_is_scored_by_the_same_verifier(samples):
    from app.core.role_map import WEIGHTS, Candidate, propose_map

    proposal = {"hurdle": [Candidate("Returns!C11", "Hurdle", 0.0, ("model: the board's hurdle",), False, None)]}
    m = propose_map(str(samples / "bid_model.xlsx"), extra=proposal)
    hurdle = m.get("hurdle")
    assert hurdle.cell == "Returns!C11" and any(e.startswith("model:") for e in hurdle.evidence)
    plain = propose_map(str(samples / "bid_model.xlsx")).get("hurdle")
    assert hurdle.confidence == pytest.approx(min(plain.confidence + WEIGHTS["model"], 1.0), abs=1e-6)
    bogus = {"tariff": [Candidate("Returns!C8", "nonsense", 0.0, ("model: guessed",), True, None)]}
    assert propose_map(str(samples / "bid_model.xlsx"), extra=bogus).get("tariff").cell == "Inputs!C12"


def test_a_map_survives_json(sample_map):
    import json

    from app.core.role_map import from_dict

    assert from_dict(json.loads(json.dumps(sample_map.to_dict()))) == sample_map


# ---------- over HTTP: the map is saved, confirmable, and gates the agents ----------


def _ambiguous_bytes(samples) -> bytes:
    import io

    wb = _two_tariffs(samples, live=True)
    wb["Inputs"]["B41"], wb["Inputs"]["C41"] = "Ambiguity marker", 1  # a different hash from the unit-test fixture
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.stack
def test_the_sample_map_is_stored_and_confirmed_by_the_rules(api_client):
    doc = next(d for d in api_client.get("/api/documents").json() if d["filename"] == "bid_model.xlsx")
    out = api_client.get(f"/api/workbooks/{doc['id']}/map").json()
    from app.core.role_map import RULES_VERSION

    assert out["status"] == "confirmed" and out["confirmed_by"] == "rules" and out["rules_version"] == RULES_VERSION
    assert out["probe"]["engine_ok"] and out["probe"]["pair"] == ["Inputs!C12", "Returns!C8"]
    assert (
        out["quality"]["roles_sure"] >= 18 and out["quality"]["formulas_matched"] == out["quality"]["formulas_compared"]
    )
    roles = {r["role"]: r for r in out["roles"]}
    assert roles["tariff"]["cell"] == "Inputs!C12" and roles["equity_irr"]["cell"] == "Returns!C8"
    assert all(r["evidence"] for r in roles.values() if r["cell"]) and len(roles) >= 19
    assert out["threshold"] == 0.8


@pytest.mark.stack
def test_an_ambiguous_model_waits_for_a_person_then_runs(api_client, samples):
    """Two equal 'Tariff' cells. Without a key the map waits for a person; with one, the model's vote,
    scored by the same verifier, may settle it, and the evidence says so. Either way a person's pick is final."""
    import time

    res = api_client.post("/api/documents", files={"file": ("ambiguous_tariff.xlsx", _ambiguous_bytes(samples))})
    assert res.status_code in (200, 201), res.text
    body = res.json()
    doc_id = body["document"]["id"]
    live = api_client.get("/api/settings/llm").json()["mode"] == "live"
    shown = api_client.get(f"/api/workbooks/{doc_id}/map").json()
    tariff = next(r for r in shown["roles"] if r["role"] == "tariff")
    if body["map_status"] == "proposed":
        time.sleep(1)
        kinds = {r["kind"] for r in api_client.get(f"/api/runs?document_id={doc_id}").json()}
        assert "reader" in kinds and "auditor" not in kinds and "engine" not in kinds, "nothing is priced on a guess"
        assert shown["status"] == "proposed" and tariff["ambiguous"] and tariff["alternatives"]
    else:
        assert live, "only a model's vote can settle a tie without a person"
        assert any(e.startswith("model:") for e in tariff["evidence"]), tariff["evidence"]

    bad = api_client.post(f"/api/workbooks/{doc_id}/map/confirm", json={"overrides": {"tariff": "Inputs!Z99"}})
    assert bad.status_code == 422
    ok = api_client.post(f"/api/workbooks/{doc_id}/map/confirm", json={"overrides": {"tariff": "Inputs!C12"}}).json()
    assert ok["status"] == "confirmed" and ok["confirmed_by"] == "user"
    tariff = next(r for r in ok["roles"] if r["role"] == "tariff")
    assert tariff["source"] == "user" and tariff["confidence"] == 1.0 and tariff["cell"] == "Inputs!C12"
    time.sleep(1)
    kinds = {r["kind"] for r in api_client.get(f"/api/runs?document_id={doc_id}").json()}
    assert {"auditor", "engine"} <= kinds
    again = api_client.post(f"/api/workbooks/{doc_id}/map/confirm", json={"overrides": {}}).json()
    assert again["status"] == "confirmed" and again["confirmed_by"] == "user"


@pytest.mark.stack
def test_the_engine_prices_the_cell_the_map_names(api_client):
    doc = next(d for d in api_client.get("/api/documents").json() if d["filename"] == "bid_model.xlsx")
    runs = [
        r
        for r in api_client.get(f"/api/runs?document_id={doc['id']}&kind=engine&status=succeeded").json()
        if not r["params"].get("scenario_id")
    ]
    assert runs, "the sample has been priced"
    roles = {r["role"]: r for r in api_client.get(f"/api/workbooks/{doc['id']}/map").json()["roles"]}
    assert runs[0]["result"]["variable"].replace("$", "") == roles["tariff"]["cell"]
    assert runs[0]["result"]["irr_cell"].replace("$", "") == roles["equity_irr"]["cell"]


# ---------- the behaviour probe (rules v2): the model's own arithmetic judges the picks ----------


def test_the_probe_moves_each_pick_and_records_what_the_model_did(sample_map):
    assert sample_map.probe and sample_map.probe["engine_ok"] and sample_map.probe["evaluations"] > 5
    assert sample_map.probe["pair"] == ["Inputs!C12", "Returns!C8"] and sample_map.probe["tariff_move"] > 0
    tariff, irr, dscr = sample_map.get("tariff"), sample_map.get("equity_irr"), sample_map.get("min_dscr")
    assert any(e.startswith("moving it 1% moves equity IRR +") for e in tariff.evidence)
    assert any("responds to the tariff" in e for e in irr.evidence)
    assert any("responds to the tariff" in e for e in dscr.evidence)
    hours, interest, modules = (
        sample_map.get("hours_per_year"),
        sample_map.get("interest_rate"),
        sample_map.get("module_price"),
    )
    assert any("the expected way" in e and "+" in e for e in hours.evidence)
    assert any("the expected way" in e and "-" in e for e in interest.evidence)
    assert any("the expected way" in e and "-" in e for e in modules.evidence)
    hurdle = sample_map.get("hurdle")
    assert any("leaves equity IRR alone" in e for e in hurdle.evidence) and hurdle.confidence >= 0.8


def test_units_are_read_and_percent_storage_is_named(sample_map):
    assert sample_map.get("interest_rate").unit == "% p.a. (stored as a whole number, 9.25 for 9.25%)"
    assert sample_map.get("debt_share").unit == "% (stored as a fraction, 0.0925 for 9.25%)"
    assert sample_map.get("tariff").unit == "INR/kWh" and sample_map.get("capacity_mw").unit == "MW (AC)"


def test_a_second_tariff_nothing_reads_is_settled_by_behaviour(samples, tmp_path):
    """The older trap: a stray 'Tariff' number that feeds nothing. Unread and inert, it loses on evidence."""
    from app.core.role_map import propose_map

    path = tmp_path / "stray.xlsx"
    _two_tariffs(samples, live=False).save(path)
    m = propose_map(str(path))
    tariff = m.get("tariff")
    assert m.status == "confirmed" and tariff.cell == "Inputs!C12" and not tariff.ambiguous
    assert any("moves equity IRR +" in e for e in tariff.evidence)
    assert all(a.cell != "Inputs!C40" or a.score < 0.6 for a in tariff.alternatives), "the stray cell is nowhere near"


def test_a_persons_pick_is_final_but_the_probe_still_tells_them(samples, tmp_path):
    from app.core.role_map import apply_overrides, propose_map

    path = str(samples / "bid_model.xlsx")
    m = apply_overrides(propose_map(path), {"tariff": "Inputs!C21"}, path)  # the interest rate, by mistake
    tariff = m.get("tariff")
    assert tariff.cell == "Inputs!C21" and tariff.confidence == 1.0 and m.confirmed_by == "user"
    assert any("the wrong way for this role" in e for e in tariff.evidence)
