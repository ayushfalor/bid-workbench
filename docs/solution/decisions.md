# Decision log

One entry per decision that someone could reasonably have made differently. Newest at the bottom.
Format: what we chose, why, what we gave up.

**D-001 Formula engine: the `formulas` Python library, gated by a parity check.**
Why: it evaluates IRR, INDEX and named ranges correctly on the sample (551 of 551 match Excel's
saved values), about 2 s to load and 0.15 s per recalculation. Gave up: a hand-written evaluator
would be faster but riskier on an unseen workbook. pycel broke on named ranges.

**D-002 Postgres is the job queue; three tables only.**
Why: one fewer service than Redis, and the runs table doubles as the audit log. Gave up: built-in
retries and scheduling of a queue library.

**D-003 File bytes live in the database.**
Why: api and worker are separate containers; no shared disk, no volume mistakes. Files are small.
Gave up: very large files (we cap uploads at 50 MB).

**D-004 Rival beliefs are frozen snapshots, one per regime.**
Why: the user's rule that rival output never changes once computed, and fair comparisons. A UI
switch selects a snapshot instead of editing one. Gave up: a free-form "aggressiveness" slider.

**D-005 Offline mode replays cached LLM outputs, keyed by file hash.**
Why: reviewers may run without an API key. Gave up: nothing for the sample files; new PDFs need a key.

**D-006 Monte Carlo in two modes: fast ladder first, tick-by-tick replay second.**
Why: the ladder needs thousands of auctions per price; the war room needs a believable minute-by-
minute story. Same rules module for both. Gave up: one unified simulator (slower or less faithful).

**D-007 Price grid INR 2.00 to 2.80, every paisa.**
Why: with imported panels the breakeven falls to about INR 2.28 (2.16 with the GST lever), below
the INR 2.25 to 2.65 range suggested earlier.

**D-008 Phases gated by `docs/phases/status.json`.**
Why: tests of unfinished phases are expected failures; closing a phase makes its tests mandatory in
CI forever after. Gave up: nothing; it is a single number in a file.

**D-009 Docs in the repo; raw notes private.**
Why: reviewers see distilled, checked documents. Raw call notes and AI chat exports go in `notes/`
(git-ignored).

**D-010 Fixes apply as formula patches on a temporary copy, not only as value overrides.**
Why: some fixes cannot be written as a value. Insurance (Inputs!C28) has no cell anywhere in the
model to override, so wiring it means adding a term to every cell of the O&M row. Restoring the
typed-over year-6 O&M cell means putting the row's formula back, not typing the number it happens
to produce today, which would go stale the moment an O&M input changed. So a fix carries two kinds
of patch. An **append** patch has `{current}` in its template, which expands to whatever the cell
holds now, formula or typed number; that is how insurance reaches all 25 years including the year
someone typed over. A **replace** patch is a complete formula, rebuilt from the row's own pattern
and translated to the target column. Patches are written to a copy of the workbook in a temp
directory and recalculated by our engine. The uploaded file is never opened for writing.
Order matters when fixes combine: every replace patch lands first, then every append patch
expands `{current}` against the result. Do it the other way round and restoring the year-6
formula silently drops the insurance that was just added to that cell.
Gave up: pure in-memory overrides. We now pay one workbook recompile per distinct patch set, so
compiled engines are cached by file hash plus the sorted patch set.

**D-011 `corrected_breakeven` applies only fixes that are certain, and excludes assumed numbers.**
Why: the number has to mean "what the model says once the things we are sure about are right".
Re-pricing modules at the mock INR 10/Wp (A-03) moves the breakeven by about 37 paise, which would
swamp everything else and bake an assumption into a headline figure. It stays a lever instead.
Gave up: a single number that includes the ALMM upside; the bridge on the Bid Brief shows it as its
own step.

**D-012 A fourth table, `settings`, for the key pasted on the Setup screen.**
Why: reviewers run with no `.env` and no terminal habit. The Setup screen takes a key, or the
passphrase that unlocks the demo key shipped encrypted in `deploy/env.enc`, checks it with one
tiny call, and keeps it in `settings`. Both the API and the worker read that row (the environment
still wins when set), so a tender uploaded later gets its model pass too. The row is a setting,
not an agent result, so write-once runs are untouched. Gave up: keeping the schema at three tables;
an environment-only key, which needed a terminal step evaluators kept tripping on.

**D-013 The live auction conditions the frozen rival draws by rejection, never by editing them.**
Why: on the day, the portal shows our price, our rank, the lowest price and the clock, and market
talk sometimes adds who is where. Each typed line is a constraint: a named rival is in and ends at
or under its last bid; an L1 line means some rival ends at or under it; rank r means r-1 rivals end
under us. The 5,000 simulated auctions are filtered to the ones that agree, and the same settlement
rules as the War Room price every tariff over the survivors. Fewer than 200 survivors means the
field is cutting below anything in its record; then every draw is bent instead (the rival's floor
capped at its bid) and the screen says so. The snapshot is never written; the same board gives the
same answer. Gave up: a live feed from the portal (it has none) and a Bayesian update of the
profiles themselves, which would have made the Rivals screen disagree with the Live screen.

**D-014 Uploaded files live in a content-addressed file store, not in the database row.**
Why: the bytes were in `documents.content` so the api and worker containers needed no shared disk.
That is the wrong trade past a laptop: dumps carry every PDF, a listing can drag binaries along, and
nothing streams. Now a file is written once under its SHA-256 (`files/ab/abcd....xlsx`) on a named
volume mounted into both containers; the row keeps name, hash, size and that path. One module
(`app/storage.py`) knows the layout, so moving to S3 or MinIO changes that module and nothing
else. An older database migrates itself on start: bytes copied out, path written, column dropped.
The backup script tars the store next to the dump. Gave up: the single-file backup; a reviewer now
restores a dump and a tar, both written by the same script.

**D-015 Tender facts are rows in `tender_facts`, written by the worker when a Reader run finishes.**
Why: facts lived only inside the Reader run's JSON result, so "what did we find for EMD" meant
digging through a blob, and nothing could be indexed, joined or compared across runs. Now each
fact is a row: field, value, unit, clause, page, quote, verified, source, the run that found it,
and for the unusual clauses a flag and the meaning. The JSON stays as the audit log of that run;
the table is the queryable store. A new run adds rows, never edits. The API reads the table first
and falls back to the JSON (older databases are backfilled on start) and then to reading the file.
Gave up: the four-table rule, knowingly; this is the second table that earned its place.

**D-016 How a model is read is an extraction with evidence, saved and confirmed, not a label match at run time.**
Why: a spreadsheet has no schema, and the old way (find the tariff cell by label when an agent
needs it) was silent when it picked the wrong cell. Now `core/role_map.py` extracts a map for
twenty roles (the four anchors the agents need and the inputs the what-ifs and tornado use): for
each, the proposed cell, the evidence, a score from fixed weights (A-28), and the runners-up. A
verifier checks every candidate against what the role demands: a typed number or a formula, a
value in range, a formula shape, not on a hidden or old sheet, read by something. Proposals come
from the rules, from a language model when a key is present (`core/map_llm.py`, labels and
formulas only, cached by file hash, never more than the "model" weight on its own), and from a
person, whose pick is final. The map is a row in `model_maps` per extraction or confirmation and
the latest row wins; the same file finds its map by hash. A required role under the threshold
makes the map "proposed": the Auditor and the Engine wait until a person confirms on Setup. The
Auditor, the Engine, the template check and the Copilot's what-ifs read the map; the label rules
remain only as the fallback for a model with no map. Gave up: a schema-free promise that needed no
human; the human step is the point, and it is pre-ticked whenever the evidence is sure.

**D-017 A person can sign a tender fact off.**
Why: the must-dos rest on facts a rule or a model pulled from the RfS, each with its quote checked
on the page by code; a bid manager still wants to say "I read it, it is right". `tender_facts`
rows carry `confirmed` and `confirmed_at`; the Tender screen has a tick per fact, the Brief shows
the sign-off on the must-dos. The fact itself never changes. Gave up: nothing; it is one column
and one endpoint.

**D-018 The map is judged by the model's own arithmetic (rules v2).**
Why: labels, kinds and ranges can agree on the wrong cell; the model cannot be fooled about what
moves its result. For every pick the extractor moves the cell by 1% through the compiled workbook
and watches equity IRR: the tariff must lift it, the IRR cell must respond, the DSCR cell must
respond, and each input must move it the way its role demands (capex down, CUF up, interest down,
a hurdle not at all). Right earns 0.3, inert costs 0.3, the wrong way costs 0.5 (A-28). A formula
cell is never probed as an input. The probe summary (which pair behaved, the IRR move, how many
recalculations) is saved with the map, and a person's override still carries the probe's note
without changing their pick. Units are read beside each role, with how a percent is stored.
Cost: about twenty recalculations at upload, 3 seconds on the sample; the result is cached per
file so the upload probes once. Gave up: a map on a workbook the engine cannot run is unprobed and
says so.

**D-019 A model-read quality line.**
Why: a reviewer should see in one line how much of the reading is sure. Under the header:
roles sure of twenty, how many a person confirmed, whether behaviour was checked, which ranked
drivers the map does not name, and how many formulas recalculate as Excel saved them. All from
the map, the Auditor's tornado and the Reader's parity; nothing new is computed.

**D-020 Our own inputs are uncertain too, and the Monte Carlo says so.**
Why: the auction side was random while our economics were one number, so "the model clears 14%
at 2.36" sounded surer than it was. Now every input the map is sure about carries a range (A-29
defaults, editable on the War Room), its slope on equity IRR is measured by recalculation across
that range, and a first-order response surface turns a draw of inputs into equity IRR at every
tariff without recalculating the workbook per draw; two exact corner recalculations report the
surface's largest gap. The hurdle probability at every price, the IRR band, and the joint chance
of winning and clearing the hurdle (same draws as the auction, joined by index) come out of it.
The board's point walk-away is untouched; beside it stands the lowest price where the model clears
the hurdle with 80% confidence (A-30). An input the map is not sure about is held at the model's
number, and the report lists it, which is how the quality of the reading shapes the accuracy of
the answer. Computed on demand from the stored Engine run and the map, cached in memory, never
stored: the Engine's numbers stand. Gave up: exact IRR per draw (81 prices x 5,000 draws x a
workbook recalculation is minutes, not a second).
