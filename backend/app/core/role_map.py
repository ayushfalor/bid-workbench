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

RULES_VERSION = 1
CONFIRM_THRESHOLD = 0.8  # A-28: a required role under this needs a person
NEAR_TIE = 0.1  # two candidates this close are ambiguous
AMBIGUITY_PENALTY = 0.2
LOOK_RIGHT = 3  # a label's value sits within this many columns to its right
WEIGHTS = {  # A-28: an exact label with the right kind and a plausible value is sure (0.9); a loose label is not (0.7)
    "defined_name": 0.6,
    "label_exact": 0.5,
    "label_loose": 0.3,
    "model": 0.3,  # a model's proposal alone, even verified, stays under the threshold
    "kind": 0.2,
    "range": 0.2,
    "shape": 0.1,
    "only_candidate": 0.1,  # one plausible cell and nothing to confuse it with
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
    ),
    Role(
        "capacity_mw",
        "Contracted capacity (MW)",
        "input",
        False,
        (r"contracted capacity", r"^capacity\b", r"capacity.*mw|mw.*capacity"),
        1,
        5000,
    ),
    Role("dc_ac_ratio", "DC/AC ratio", "input", False, (r"dc\s*/\s*ac", r"dc.?ac ratio"), 0.8, 2.5),
    Role("cuf", "CUF", "any", False, (r"\bcuf\b", r"\bplf\b", r"capacity (utilisation|utilization)"), 0.05, 0.6),
    Role("degradation", "Annual degradation", "input", False, (r"degradation",), 0, 0.05),
    Role("losses", "Losses", "input", False, (r"losses", r"\bloss\b"), 0, 0.25),
    Role(
        "hours_per_year", "Hours per year", "input", False, (r"hours per year", r"hours/yr", r"\bhours\b"), 8000, 9000
    ),
    Role("capex_per_mw", "Capex per MW", "any", False, (r"^capex\b", r"capex.*mw", r"capital cost"), 100, 100000),
    Role("debt_share", "Debt share", "input", False, (r"debt share", r"gearing", r"debt ratio", r"debt %"), 0, 1),
    Role(
        "interest_rate", "Interest rate", "input", False, (r"interest rate", r"cost of debt", r"\binterest\b"), 0.01, 20
    ),
    Role(
        "loan_tenor_years", "Loan tenor (years)", "input", False, (r"tenor", r"loan term", r"repayment period"), 1, 30
    ),
    Role("om_cost", "O&M cost", "input", False, (r"o&m cost", r"o&m\b", r"\bopex\b", r"operating cost"), 0, 1e6),
    Role("om_escalation", "O&M escalation", "input", False, (r"o&m escalation", r"escalation"), 0, 0.15),
    Role("insurance", "Insurance", "input", False, (r"insurance",), 0, 0.05),
    Role("tax_rate", "Tax rate", "input", False, (r"tax rate", r"^tax\b", r"corporate tax"), 0, 0.6),
    Role("ppa_term_years", "PPA term (years)", "input", False, (r"ppa term", r"ppa tenure", r"contract term"), 10, 40),
    Role("module_price", "Module price", "any", False, (r"pv modules?", r"module price", r"\bmodules?\b"), 0, 1e6),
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


@dataclass(frozen=True)
class ModelMap:
    sha256: str
    rules_version: int
    roles: tuple[RoleMap, ...]
    missing_required: tuple[str, ...]
    status: Literal["confirmed", "proposed", "refused"]
    confirmed_by: str | None  # rules | user | None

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
    _engine: Any = None

    def value(self, cell: str) -> float | None:
        """Cached value when the file has one; else our own recalculation, compiled once."""
        if cell in self.typed:
            return self.typed[cell]
        if self.cached.get(cell) is not None:
            return self.cached[cell]
        if cell not in self.formulas:
            return None
        try:
            if self._engine is None:
                self._engine = get_engine(self.path)
            got = self._engine.evaluate({}, [cell]).get(self._engine.normalize_ref(cell))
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
    for item in structure.get("unreferenced_numbers", []):
        cell = item.get("cell") if isinstance(item, dict) else f"{item[0]}!{item[1]}"
        dependents.setdefault(cell, 0)
    return _Book(labels, formulas, typed, cached, names, {ws.title for ws in wbf.worksheets}, path, legacy, dependents)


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
    if not is_formula and book.dependents.get(cell) == 0:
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


def propose_map(path: str, extra: dict[str, list[Candidate]] | None = None) -> ModelMap:
    """The map the rules (and any extra proposals) can make of this file. Same file, same map."""
    import hashlib
    from pathlib import Path

    book = _read(path)
    roles = tuple(_role_map(role, _candidates(role, book, (extra or {}).get(role.key, [])), "rules") for role in ROLES)
    missing, status, by = _status(roles)
    return ModelMap(hashlib.sha256(Path(path).read_bytes()).hexdigest(), RULES_VERSION, roles, missing, status, by)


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
    )
