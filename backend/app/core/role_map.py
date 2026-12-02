"""The model map: how the app reads a bid model, extracted with evidence, scored, saved and confirmed (D-016).

A spreadsheet has no schema, so the app has to find the cells it needs. Before, that was a label
match at run time, silent when wrong. Now it is an extraction: every role the app needs gets a
proposed cell with the evidence for it, a score built from fixed weights (A-28), and the runners-up.
A verifier checks each candidate against what the role demands: a typed number or a formula, a
value in range, a formula shape. The map is saved per file and confirmed, by the rules when every
required role is sure, by a person otherwise. Everything downstream reads the map.

Proposals can come from three places and are scored the same way: the rules here, a language
model (core.map_llm, only with a key), and a person's override, which is final.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from typing import Any, Literal

from openpyxl import load_workbook

from .excel_engine import EngineError, get_engine
from .workbook_reader import read_structure

RULES_VERSION = 2  # 2: the behaviour probe and units
CONFIRM_THRESHOLD = 0.8  # A-28: a required role under this needs a person
NEAR_TIE = 0.1  # two candidates this close are ambiguous
AMBIGUITY_PENALTY = 0.25  # enough to take a perfect tie under the threshold
LOOK_RIGHT = 3  # a label's value sits within this many columns to its right
PROBE_STEP = 0.01  # move an input by 1% of its value (by 0.01 when it is zero) and watch equity IRR
PROBE_MIN_MOVE = 1e-7  # below this, the model did not react
PERCENT_ROLES = {
    "hurdle",
    "cuf",
    "degradation",
    "losses",
    "debt_share",
    "interest_rate",
    "om_escalation",
    "insurance",
    "tax_rate",
}
WEIGHTS = {  # A-28: an exact label with the right kind and a plausible value is sure (0.9); a loose label is not (0.7)
    "defined_name": 0.6,
    "label_exact": 0.5,
    "label_loose": 0.3,
    "model": 0.3,  # a model's proposal alone, even verified, stays under the threshold
    "kind": 0.2,
    "range": 0.2,
    "shape": 0.1,
    "only_candidate": 0.1,  # one plausible cell and nothing to confuse it with
    "probe_right": 0.3,  # moving it 1% moves equity IRR the way the role must
    "probe_still": -0.3,  # moving it does nothing: the model does not use this cell
    "probe_wrong": -0.5,  # moving it moves equity IRR the wrong way
    "legacy_sheet": -0.4,  # a hidden sheet, or one named like an old copy
    "unused": -0.4,  # a typed number nothing in the workbook reads
}
LEGACY_SHEET = re.compile(r"old|legacy|backup|archive|copy|prev|_v\d|draft", re.I)
Kind = Literal["input", "output", "any"]


@dataclass(frozen=True)
class Role:
    key: str
    title: str
    kind: Kind  # input: a typed number; output: a formula; any: either
    required: bool
    patterns: tuple[str, ...]  # label regexes, best first
    low: float | None
    high: float | None
    shape: str | None = None  # a function the formula should contain
    names: tuple[str, ...] = ()  # defined names that mean this role
    direction: int | None = None  # how equity IRR moves when this input goes up: +1, -1, 0 (must not), None (either)


ROLES: tuple[Role, ...] = (
    Role(
        "tariff",
        "Tariff input",
        "input",
        True,
        (r"^tariff", r"tariff.*kwh|kwh.*tariff", r"tariff"),
        0.5,
        20,
        None,
        ("TARIFF",),
        direction=1,
    ),
    Role("equity_irr", "Equity IRR result", "output", True, (r"equity irr", r"irr.*equity|equity.*irr"), -1, 1, "IRR"),
    Role("min_dscr", "Minimum DSCR result", "output", False, (r"min(imum)? dscr", r"dscr"), 0, 20, "MIN"),
    Role(
        "hurdle",
        "Hurdle rate",
        "input",
        False,
        (r"hurdle", r"target.*irr|irr.*target", r"required.*(irr|return)"),
        0,
        1,
        direction=0,
    ),
    Role(
        "capacity_mw",
        "Contracted capacity (MW)",
        "input",
        False,
        (r"contracted capacity", r"^capacity\b", r"capacity.*mw|mw.*capacity"),
        1,
        5000,
        direction=None,
    ),
    Role("dc_ac_ratio", "DC/AC ratio", "input", False, (r"dc\s*/\s*ac", r"dc.?ac ratio"), 0.8, 2.5, direction=-1),
    Role(
        "cuf",
        "CUF",
        "any",
        False,
        (r"\bcuf\b", r"\bplf\b", r"capacity (utilisation|utilization)"),
        0.05,
        0.6,
        direction=1,
    ),
    Role("degradation", "Annual degradation", "input", False, (r"degradation",), 0, 0.05, direction=-1),
    Role("losses", "Losses", "input", False, (r"losses", r"\bloss\b"), 0, 0.25, direction=-1),
    Role(
        "hours_per_year",
        "Hours per year",
        "input",
        False,
        (r"hours per year", r"hours/yr", r"\bhours\b"),
        8000,
        9000,
        direction=1,
    ),
    Role(
        "capex_per_mw",
        "Capex per MW",
        "any",
        False,
        (r"^capex\b", r"capex.*mw", r"capital cost"),
        100,
        100000,
        direction=-1,
    ),
    Role(
        "debt_share",
        "Debt share",
        "input",
        False,
        (r"debt share", r"gearing", r"debt ratio", r"debt %"),
        0,
        1,
        direction=None,
    ),
    Role(
        "interest_rate",
        "Interest rate",
        "input",
        False,
        (r"interest rate", r"cost of debt", r"\binterest\b"),
        0.01,
        20,
        direction=-1,
    ),
    Role(
        "loan_tenor_years",
        "Loan tenor (years)",
        "input",
        False,
        (r"tenor", r"loan term", r"repayment period"),
        1,
        30,
        direction=None,
    ),
    Role(
        "om_cost",
        "O&M cost",
        "input",
        False,
        (r"o&m cost", r"o&m\b", r"\bopex\b", r"operating cost"),
        0,
        1e6,
        direction=-1,
    ),
    Role("om_escalation", "O&M escalation", "input", False, (r"o&m escalation", r"escalation"), 0, 0.15, direction=-1),
    Role("insurance", "Insurance", "input", False, (r"insurance",), 0, 0.05, direction=-1),
    Role("tax_rate", "Tax rate", "input", False, (r"tax rate", r"^tax\b", r"corporate tax"), 0, 0.6, direction=-1),
    Role(
        "ppa_term_years",
        "PPA term (years)",
        "input",
        False,
        (r"ppa term", r"ppa tenure", r"contract term"),
        10,
        40,
        direction=None,
    ),
    Role(
        "module_price",
        "Module price",
        "any",
        False,
        (r"pv modules?", r"module price", r"\bmodules?\b"),
        0,
        1e6,
        direction=-1,
    ),
)
ROLE_BY_KEY = {r.key: r for r in ROLES}


@dataclass(frozen=True)
class Candidate:
    cell: str  # Sheet!A1
    label: str
    score: float
    evidence: tuple[str, ...]
    is_formula: bool
    value: float | None


@dataclass(frozen=True)
class RoleMap:
    role: str
    title: str
    required: bool
    cell: str | None
    label: str
    confidence: float
    evidence: tuple[str, ...]
    alternatives: tuple[Candidate, ...]
    source: Literal["rules", "llm", "user"]
    ambiguous: bool = False
    unit: str = ""  # what the sheet says the number is in, and how a percent is stored


@dataclass(frozen=True)
class ModelMap:
    sha256: str
    rules_version: int
    roles: tuple[RoleMap, ...]
    missing_required: tuple[str, ...]
    status: Literal["confirmed", "proposed", "refused"]
    confirmed_by: str | None  # rules | user | None
    probe: dict[str, Any] | None = None  # what moving the inputs did to equity IRR, in the model's own arithmetic

    def cells(self) -> dict[str, str | None]:
        return {r.role: r.cell for r in self.roles}

    def get(self, role: str) -> RoleMap | None:
        return next((r for r in self.roles if r.role == role), None)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------- reading the workbook once ----------


@dataclass
class _Book:
    labels: list[tuple[str, str, str, bool]]  # (label text, target cell, sheet, target is formula)
    formulas: dict[str, str]
    typed: dict[str, float]
    cached: dict[str, float | None]
    names: dict[str, str]
    sheets: set[str]
    path: str
    legacy: set[str]  # hidden sheets and old copies
    dependents: dict[str, int]  # how many formulas read each typed number
    units: dict[str, str]  # the unit text beside each labelled number, as the Reader saw it
    _engine: Any = None

    def engine(self):
        if self._engine is None:
            self._engine = get_engine(self.path)
        return self._engine

    def value(self, cell: str) -> float | None:
        """Cached value when the file has one; else our own recalculation, compiled once."""
        if cell in self.typed:
            return self.typed[cell]
        if self.cached.get(cell) is not None:
            return self.cached[cell]
        if cell not in self.formulas:
            return None
        try:
            got = self.engine().evaluate({}, [cell]).get(self.engine().normalize_ref(cell))
        except (EngineError, Exception):  # a workbook the engine cannot run still gets a map, with less confidence
            return None
        return float(got) if isinstance(got, (int, float)) and not isinstance(got, bool) else None


def _number(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _read(path: str) -> _Book:
    wbf = load_workbook(path, data_only=False)
    wbv = load_workbook(path, data_only=True)
    labels, formulas, typed, cached = [], {}, {}, {}
    for ws in wbf.worksheets:
        wsv = wbv[ws.title]
        for row in ws.iter_rows():
            for c in row:
                v = c.value
                ref = f"{ws.title}!{c.coordinate}"
                if isinstance(v, str) and v.startswith("="):
                    formulas[ref] = v
                    cached[ref] = _number(wsv[c.coordinate].value)
                elif _number(v) is not None:
                    typed[ref] = float(v)
                elif isinstance(v, str) and v.strip():
                    for col in range(c.column + 1, min(c.column + LOOK_RIGHT, ws.max_column) + 1):
                        t = ws.cell(row=c.row, column=col)
                        if t.value is None or (isinstance(t.value, str) and not t.value.startswith("=")):
                            continue
                        labels.append((v.strip(), f"{ws.title}!{t.coordinate}", ws.title, str(t.value).startswith("=")))
                        break
    names = {}
    for name, dn in wbf.defined_names.items():
        target = str(dn.attr_text).replace("$", "")
        if "!" in target:
            names[name.upper()] = target.split(",")[0]
    legacy = {ws.title for ws in wbf.worksheets if ws.sheet_state != "visible" or LEGACY_SHEET.search(ws.title)}
    structure = read_structure(path)
    dependents = {i["cell"]: int(i.get("dependents", 0)) for i in structure.get("inputs", [])}
    units = {i["cell"]: str(i.get("unit") or "") for i in structure.get("inputs", [])}
    for item in structure.get("unreferenced_numbers", []):
        cell = item.get("cell") if isinstance(item, dict) else f"{item[0]}!{item[1]}"
        dependents.setdefault(cell, 0)
        if isinstance(item, dict):
            units.setdefault(cell, str(item.get("unit") or ""))
    sheets = {ws.title for ws in wbf.worksheets}
    return _Book(labels, formulas, typed, cached, names, sheets, path, legacy, dependents, units)


# ---------- candidates, verified ----------


def _label_candidates(role: Role, book: _Book) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for rank, pattern in enumerate(role.patterns):
        reg = re.compile(pattern, re.I)
        for label, cell, _sheet, _is_formula in book.labels:
            if not reg.search(label) or cell in found:
                continue
            weight = WEIGHTS["label_exact"] if rank == 0 else WEIGHTS["label_loose"]
            found[cell] = {"label": label, "score": weight, "evidence": [f"label '{label}' beside it"]}
    return found


def _name_candidates(role: Role, book: _Book) -> dict[str, dict[str, Any]]:
    return {
        book.names[n]: {"label": n, "score": WEIGHTS["defined_name"], "evidence": [f"defined name {n}"]}
        for n in role.names
        if n in book.names
    }


def _verify(role: Role, cell: str, label: str, score: float, evidence: list[str], book: _Book) -> Candidate:
    is_formula = cell in book.formulas
    kind_ok = (role.kind == "input" and not is_formula) or (role.kind == "output" and is_formula) or role.kind == "any"
    if kind_ok:
        score += WEIGHTS["kind"]
        evidence.append("a formula, as the role needs" if is_formula else "a typed number, as the role needs")
    else:
        evidence.append(
            "a formula where a typed number was expected"
            if is_formula
            else "a typed number where a formula was expected"
        )
    value = book.value(cell)
    if value is not None and role.low is not None and role.low <= value <= role.high:
        score += WEIGHTS["range"]
        evidence.append(f"value {value:g} is in the expected range")
    elif value is not None:
        evidence.append(f"value {value:g} is outside the expected range {role.low:g} to {role.high:g}")
    if role.shape and is_formula and role.shape.upper() in book.formulas[cell].upper():
        score += WEIGHTS["shape"]
        evidence.append(f"formula uses {role.shape}()")
    sheet = cell.rsplit("!", 1)[0]
    if sheet in book.legacy:
        score += WEIGHTS["legacy_sheet"]
        evidence.append(f"on '{sheet}', a hidden sheet or an old copy")
    if not is_formula and book.dependents.get(cell) == 0 and role.direction != 0:
        score += WEIGHTS["unused"]
        evidence.append("nothing in the workbook reads it")
    return Candidate(cell, label, round(min(max(score, 0.0), 1.0), 3), tuple(evidence), is_formula, value)


def _candidates(role: Role, book: _Book, extra: Iterable[Candidate]) -> list[Candidate]:
    pool = _label_candidates(role, book)
    for cell, cand in _name_candidates(role, book).items():
        if cell in pool:
            pool[cell]["score"] += cand["score"]
            pool[cell]["evidence"] += cand["evidence"]
        else:
            pool[cell] = cand
    for cand in extra:  # a model's proposals, scored with everyone else
        if cand.cell in pool:
            pool[cand.cell]["score"] += WEIGHTS["model"]
            pool[cand.cell]["evidence"] += list(cand.evidence)
        elif cand.cell in book.formulas or cand.cell in book.typed:
            pool[cand.cell] = {"label": cand.label, "score": WEIGHTS["model"], "evidence": list(cand.evidence)}
    verified = [_verify(role, cell, c["label"], c["score"], list(c["evidence"]), book) for cell, c in pool.items()]
    return sorted(verified, key=lambda c: (-c.score, c.cell))


# ---------- the behaviour probe: the model's own arithmetic judges the picks ----------


class _Probe:
    """Equity IRR before and after a 1% move of a cell, through the compiled workbook."""

    def __init__(self, book: _Book, irr_cell: str, dscr_cell: str | None) -> None:
        self.book, self.irr_cell, self.dscr_cell, self.evaluations = book, irr_cell, dscr_cell, 0
        outputs = [c for c in (irr_cell, dscr_cell) if c]
        base = self._evaluate({}, outputs)
        self.base_irr = base.get(irr_cell)
        self.base_dscr = base.get(dscr_cell) if dscr_cell else None

    def _evaluate(self, overrides: dict[str, float], outputs: list[str]) -> dict[str, float | None]:
        eng = self.book.engine()
        self.evaluations += 1
        got = eng.evaluate(overrides, outputs)
        return {c: _number(got.get(eng.normalize_ref(c))) for c in outputs}

    def moved(self, cell: str) -> tuple[float | None, float | None]:
        """(change in equity IRR, change in min DSCR) after moving `cell` by 1% of its value."""
        now = self.book.value(cell)
        if now is None or self.base_irr is None:
            return None, None
        step = now * PROBE_STEP if now else PROBE_STEP
        outputs = [c for c in (self.irr_cell, self.dscr_cell) if c]
        after = self._evaluate({cell: now + step}, outputs)
        d_irr = None if after.get(self.irr_cell) is None else after[self.irr_cell] - self.base_irr
        d_dscr = None
        if self.dscr_cell and after.get(self.dscr_cell) is not None and self.base_dscr is not None:
            d_dscr = after[self.dscr_cell] - self.base_dscr
        return d_irr, d_dscr


def _with(c: Candidate, weight: str, note: str) -> Candidate:
    if note in c.evidence:  # the same verdict from a second pairing adds nothing
        return c
    score = round(min(max(c.score + WEIGHTS[weight], 0.0), 1.0), 3)
    return replace(c, score=score, evidence=(*c.evidence, note))


def _mark(cands: list[Candidate], cell: str, weight: str, note: str) -> list[Candidate]:
    return [_with(c, weight, note) if c.cell == cell else c for c in cands]


def _anchor_probe(book: _Book, ranked: dict[str, list[Candidate]]) -> tuple[_Probe | None, dict[str, Any]]:
    """Find the (tariff, equity IRR) pair that behaves: moving the tariff up must lift the IRR.

    Tries the top two of each. Every tariff candidate is judged against the IRR cell that works, so
    a second live tariff earns the same credit and the tie is left for a person; a tariff that moves
    nothing, or an IRR cell that responds to nothing, earns probe_still.
    """
    tariffs = [c for c in ranked.get("tariff", []) if not c.is_formula][:2]  # an input is a typed number
    irrs = ranked.get("equity_irr", [])[:2]
    dscr = next((c.cell for c in ranked.get("min_dscr", [])[:1]), None)
    summary: dict[str, Any] = {"engine_ok": False, "evaluations": 0, "pair": None}
    if not tariffs or not irrs:
        return None, summary
    try:
        for irr in irrs:
            probe = _Probe(book, irr.cell, dscr)
            summary["engine_ok"] = True
            moves = {c.cell: probe.moved(c.cell) for c in tariffs}
            summary["evaluations"] = probe.evaluations
            lifted = [c for c in tariffs if (moves[c.cell][0] or 0.0) > PROBE_MIN_MOVE]
            if not lifted:
                ranked["equity_irr"] = _mark(
                    ranked["equity_irr"], irr.cell, "probe_still", "does not respond to the tariff"
                )
                continue
            for c in tariffs:
                d_irr = moves[c.cell][0]
                if c in lifted:
                    ranked["tariff"] = _mark(
                        ranked["tariff"], c.cell, "probe_right", f"moving it 1% moves equity IRR {d_irr:+.4f}"
                    )
                else:
                    ranked["tariff"] = _mark(
                        ranked["tariff"], c.cell, "probe_still", "moving it 1% does not lift equity IRR"
                    )
            ranked["equity_irr"] = _mark(
                ranked["equity_irr"], irr.cell, "probe_right", "responds to the tariff, as equity IRR must"
            )
            first = lifted[0]
            d_dscr = moves[first.cell][1]
            if dscr and d_dscr is not None:
                ok = d_dscr > PROBE_MIN_MOVE
                note = "responds to the tariff, as DSCR must" if ok else "does not respond to the tariff"
                ranked["min_dscr"] = _mark(ranked["min_dscr"], dscr, "probe_right" if ok else "probe_still", note)
            summary.update(
                pair=[first.cell, irr.cell],
                base_irr=probe.base_irr,
                base_dscr=probe.base_dscr,
                tariff_move=moves[first.cell][0],
            )
            return probe, summary
    except (EngineError, Exception) as exc:  # a workbook the engine cannot run still gets a map, unprobed
        summary["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        return None, summary
    return None, summary


def _input_probe(role: Role, ranked: list[Candidate], probe: _Probe) -> list[Candidate]:
    """The top candidate, and a runner-up within a near tie, judged by how equity IRR moves."""
    if role.key in ("tariff", "equity_irr", "min_dscr") or not ranked:
        return ranked
    out = list(ranked)
    best = ranked[0].score
    for i, c in enumerate(ranked[:2]):
        if i and c.score < best - NEAR_TIE:
            break
        if role.kind == "input" and c.is_formula:
            continue  # a formula cannot be the input; overriding it would prove nothing
        d_irr, _ = probe.moved(c.cell)
        if d_irr is None:
            continue
        still = abs(d_irr) < PROBE_MIN_MOVE
        if role.direction == 0:
            note = (
                "leaves equity IRR alone, as a target should"
                if still
                else f"moves equity IRR {d_irr:+.4f}, which a target must not"
            )
            out[i] = _with(c, "probe_right" if still else "probe_wrong", note)
        elif still:
            out[i] = _with(c, "probe_still", "moving it 1% does not move equity IRR")
        elif role.direction is None or (d_irr > 0) == (role.direction > 0):
            out[i] = _with(c, "probe_right", f"moving it 1% moves equity IRR {d_irr:+.4f}, the expected way")
        else:
            out[i] = _with(c, "probe_wrong", f"moving it 1% moves equity IRR {d_irr:+.4f}, the wrong way")
    return sorted(out, key=lambda c: (-c.score, c.cell))


def _unit(role: Role, cell: str | None, book: _Book) -> str:
    if not cell:
        return ""
    text = book.units.get(cell, "")
    if role.key in PERCENT_ROLES:
        value = book.value(cell)
        if value is not None:
            stored = (
                "stored as a whole number, 9.25 for 9.25%" if value > 1 else "stored as a fraction, 0.0925 for 9.25%"
            )
            return f"{text} ({stored})" if text else stored
    return text


def _role_map(role: Role, ranked: list[Candidate], source: str) -> RoleMap:
    if not ranked:
        return RoleMap(role.key, role.title, role.required, None, "", 0.0, ("no cell found",), (), "rules")
    best, rest = ranked[0], ranked[1:3]
    ambiguous = bool(rest) and rest[0].score >= best.score - NEAR_TIE
    confidence = best.score - (AMBIGUITY_PENALTY if ambiguous else 0.0)
    evidence = best.evidence + ((f"close call with {rest[0].cell} ('{rest[0].label}')",) if ambiguous else ())
    if len(ranked) == 1:
        confidence += WEIGHTS["only_candidate"]
        evidence = (*evidence, "the only cell that fits")
    return RoleMap(
        role.key,
        role.title,
        role.required,
        best.cell,
        best.label,
        round(min(max(confidence, 0.0), 1.0), 3),
        evidence,
        tuple(rest),
        source,
        ambiguous,
    )


def _status(roles: tuple[RoleMap, ...]) -> tuple[tuple[str, ...], str, str | None]:
    missing = tuple(r.title for r in roles if r.required and r.cell is None)
    if missing:
        return missing, "refused", None
    unsure = [r for r in roles if r.required and r.confidence < CONFIRM_THRESHOLD]
    return (), ("proposed" if unsure else "confirmed"), (None if unsure else "rules")


_CACHE: dict[tuple[str, tuple[tuple[str, str], ...]], ModelMap] = {}
_CACHE_LIMIT = 64


def propose_map(path: str, extra: dict[str, list[Candidate]] | None = None) -> ModelMap:
    """The map the rules (and any extra proposals) can make of this file, judged by the model's own
    arithmetic. Same file, same map; the result is kept in memory so an upload probes once."""
    import hashlib
    from pathlib import Path

    sha = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    key = (sha, tuple(sorted((role, c.cell) for role, cs in (extra or {}).items() for c in cs)))
    if key in _CACHE:
        return _CACHE[key]
    book = _read(path)
    ranked = {role.key: _candidates(role, book, (extra or {}).get(role.key, [])) for role in ROLES}
    probe, summary = _anchor_probe(book, ranked)
    if probe is not None:
        for role in ROLES:
            ranked[role.key] = _input_probe(role, ranked[role.key], probe)
        summary["evaluations"] = probe.evaluations
    roles = tuple(
        replace(rm, unit=_unit(role, rm.cell, book))
        for role in ROLES
        for rm in (_role_map(role, ranked[role.key], "rules"),)
    )
    missing, status, by = _status(roles)
    out = ModelMap(sha, RULES_VERSION, roles, missing, status, by, summary)
    if len(_CACHE) >= _CACHE_LIMIT:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = out
    return out


def apply_overrides(current: ModelMap, overrides: dict[str, str], path: str) -> ModelMap:
    """A person's picks are final: full confidence, the map confirmed by them. A cell must exist."""
    book = _read(path)
    roles = list(current.roles)
    for key, cell in overrides.items():
        role = ROLE_BY_KEY.get(key)
        if role is None:
            raise ValueError(f"Unknown role {key!r}")
        cell = _normalize(cell, book)
        if cell not in book.formulas and cell not in book.typed:
            raise ValueError(f"{cell} is not a number or a formula cell in this workbook")
        verified = _verify(role, cell, next((lb for lb, c, _s, _f in book.labels if c == cell), ""), 0.0, [], book)
        verified = _probe_override(role, verified, current, book)
        idx = next(i for i, r in enumerate(roles) if r.role == key)
        roles[idx] = RoleMap(
            key,
            role.title,
            role.required,
            cell,
            verified.label,
            1.0,
            ("confirmed by a person", *verified.evidence),
            roles[idx].alternatives,
            "user",
            False,
            _unit(role, cell, book),
        )
    out = tuple(roles)
    missing = tuple(r.title for r in out if r.required and r.cell is None)
    return replace(
        current,
        roles=out,
        missing_required=missing,
        status="refused" if missing else "confirmed",
        confirmed_by=None if missing else "user",
    )


def _probe_override(role: Role, cand: Candidate, current: ModelMap, book: _Book) -> Candidate:
    """What a person's pick does in the model's arithmetic, as a note; it never changes their pick."""
    irr = current.get("equity_irr")
    if irr is None or not irr.cell or role.key == "equity_irr":
        return cand
    dscr = current.get("min_dscr")
    try:
        probe = _Probe(book, irr.cell, dscr.cell if dscr else None)
        d_irr, _ = probe.moved(cand.cell)
    except (EngineError, Exception):
        return cand
    if d_irr is None:
        return cand
    if abs(d_irr) < PROBE_MIN_MOVE:
        return replace(cand, evidence=(*cand.evidence, "note: moving it 1% does not move equity IRR"))
    wrong = role.direction is not None and role.direction != 0 and (d_irr > 0) != (role.direction > 0)
    note = f"moving it 1% moves equity IRR {d_irr:+.4f}" + (", the wrong way for this role" if wrong else "")
    return replace(cand, evidence=(*cand.evidence, note))


def _normalize(cell: str, book: _Book) -> str:
    text = cell.replace("$", "").strip()
    if "!" in text:
        sheet, coord = text.rsplit("!", 1)
        return f"{sheet.strip().strip(chr(39))}!{coord.upper()}"
    if text.upper() in book.names:
        return book.names[text.upper()]
    raise ValueError(f"{cell!r} needs a sheet, like Inputs!C12")


def from_dict(data: dict[str, Any]) -> ModelMap:
    roles = tuple(
        RoleMap(
            **{
                "unit": "",
                **r,
                "evidence": tuple(r["evidence"]),
                "alternatives": tuple(Candidate(**{**a, "evidence": tuple(a["evidence"])}) for a in r["alternatives"]),
            }
        )
        for r in data["roles"]
    )
    return ModelMap(
        data["sha256"],
        data["rules_version"],
        roles,
        tuple(data["missing_required"]),
        data["status"],
        data.get("confirmed_by"),
        data.get("probe"),
    )
