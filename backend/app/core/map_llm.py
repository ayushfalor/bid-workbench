"""A model proposes cells for the roles the rules could not settle; the verifier scores every proposal (D-016).

Only with a key. The prompt carries the workbook's labels and formulas, never its numbers, so the
model names cells by what they are called and how they are computed. Its answer is cached by file
hash (rule 7), and nothing it says reaches the map unverified: a proposal gets the fixed "model"
weight plus whatever the kind, range and shape checks add, and a model-only proposal always stays
under the confirmation threshold.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

from openpyxl import load_workbook

from ..config import get_settings
from ..keys import api_key, llm_mode
from .role_map import ROLES, Candidate

log = logging.getLogger(__name__)
MAX_LINES = 400  # labels and formulas handed to the model; enough for a few sheets of inputs
MAX_TOKENS = 1500


def _listing(path: str) -> str:
    """One line per labelled cell: sheet!cell | label | typed number or formula (numbers shown as 'number')."""
    wb = load_workbook(path, data_only=False)
    lines: list[str] = []
    for ws in wb.worksheets:
        if ws.sheet_state != "visible":
            continue
        for row in ws.iter_rows():
            for c in row:
                if not (isinstance(c.value, str) and c.value.strip() and not c.value.startswith("=")):
                    continue
                for col in range(c.column + 1, min(c.column + 3, ws.max_column) + 1):
                    t = ws.cell(row=c.row, column=col)
                    if t.value is None or (isinstance(t.value, str) and not t.value.startswith("=")):
                        continue
                    what = t.value if isinstance(t.value, str) else "number"
                    lines.append(f"{ws.title}!{t.coordinate} | {c.value.strip()[:60]} | {str(what)[:80]}")
                    break
                if len(lines) >= MAX_LINES:
                    return "\n".join(lines)
    return "\n".join(lines)


def _prompt(listing: str) -> str:
    kinds = {"output": "a formula", "input": "a typed input", "any": "either"}
    roles = "\n".join(f"- {r.key}: {r.title} ({kinds[r.kind]})" for r in ROLES)
    return (
        "This is a renewable-energy bid model in a spreadsheet: one line per labelled cell, as sheet!cell | label | "
        "'number' or the formula.\nFor each role below, name the ONE cell that plays it, or omit the role. Return ONLY "
        'a JSON object: {role: {"cell": "Sheet!A1", "why": "<10 words>"}}.\n\n'
        f"Roles:\n{roles}\n\nCells:\n{listing}"
    )


def _cache_file(path: str) -> Path:
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return Path(get_settings().cache_dir) / f"map-{digest}.json"


def propose_with_model(path: str) -> dict[str, list[Candidate]]:
    """Role -> [Candidate] from the model, from the cache when this file was seen before, {} without a key."""
    cache = _cache_file(path)
    if cache.is_file():
        raw = json.loads(cache.read_text())
    elif llm_mode() != "live":
        return {}
    else:
        import anthropic

        settings = get_settings()
        response = anthropic.Anthropic(api_key=api_key()).messages.create(
            model=settings.llm_model_smart,
            max_tokens=MAX_TOKENS,
            messages=[{"role": "user", "content": _prompt(_listing(path))}],
        )
        text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text")
        start, end = text.find("{"), text.rfind("}")
        raw = json.loads(text[start : end + 1]) if start >= 0 and end > start else {}
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(raw, indent=1))
    known = {r.key for r in ROLES}
    out: dict[str, list[Candidate]] = {}
    for role, item in raw.items():
        if role not in known or not isinstance(item, dict) or not item.get("cell"):
            continue
        cell = str(item["cell"]).replace("$", "")
        out[role] = [Candidate(cell, "", 0.0, (f"model: {str(item.get('why', ''))[:80]}",), False, None)]
    return out
