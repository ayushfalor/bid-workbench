// Thin typed client. Same-origin paths: nginx (Docker) or Vite (dev) forwards them to the API.
// The UI only formats what comes back; it never computes a bid number itself.

export type Health = { status: string; version: string; database: string; llm_mode: string; runs: Record<string, number> };
export type Agent = { kind: string; title: string; job: string; built: boolean };
export type Doc = { id: string; kind: string; filename: string; size_bytes: number; created_at: string; meta: Record<string, unknown> };
export type Run = {
  id: string;
  kind: string;
  status: "queued" | "running" | "succeeded" | "failed";
  document_id: string | null;
  params: Record<string, unknown>;
  progress: number;
  message: string | null;
  error: string | null;
  result: Record<string, unknown> | null;
  cost_usd: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
};
export type GoalSeek = { value: number | null; achieved: number | null; iterations: number; converged: boolean; elapsed_ms: number; message: string };

export type BridgeStep = { label: string; where: string | null; delta: number; after: number; assumed: boolean };
export type Driver = { cell: string; label: string; value: number; low: number; high: number; swing: number; exact: boolean };
export type MustDo = { cr: number; per_mw_inr: number; our_mw: number; from: string; clause: string; pdf_page: number | null; quote: string; confirmed?: boolean; fact_id?: number | null };
export type Brief = {
  document_id: string;
  as_received: number | null;
  corrected: number | null;
  entry_bid: number | null;
  target_low: number | null;
  target_high: number | null;
  walk_away: number | null;
  reasons: string[];
  basis: string[];
  bridge: BridgeStep[];
  depends_most_on: Driver[];
  must_dos: Record<string, MustDo>;
  snapshot_id: string | null;
  sources: Record<string, string>;
  pending: string[];
  problems: Record<string, string>;
};

export type Fix = { overrides: Record<string, unknown>; formula_patches: Record<string, string>; note: string };
export type Finding = {
  id: string;
  where: string;
  severity: "high" | "medium" | "low" | "info";
  title: string;
  evidence: string;
  impact_inr_per_kwh: number | null;
  fix: Fix | null;
  assumptions: string[];
  clauses: string[];
};
export type Findings = {
  document_id: string;
  tender_facts_used: number;
  breakeven_as_received: number;
  corrected_breakeven: number;
  findings: Finding[];
};

export type LadderPoint = {
  tariff: number;
  p_win_any: number;
  p_win_full: number;
  expected_mw: number;
  p_h1_eliminated: number;
  equity_irr: number | null;
  min_dscr: number | null;
  npv_cr: number | null;
  expected_value_cr: number | null;
};
export type Recommendation = { entry_bid: number; target_low: number; target_high: number; walk_away: number; reasons: string[] };
export type EngineResult = {
  breakeven_tariff: number | null;
  our_mw?: number;
  dscr_tariff: number | null;
  hurdle: number;
  curve: { tariff: number; equity_irr: number | null; min_dscr: number | null }[];
  ladder: LadderPoint[];
  recommendation: Recommendation | null;
  snapshot_id: string | null;
  regime?: string;
  why_no_ladder?: string;
};

export type RivalProfile = {
  name: string;
  archetype: "leader" | "mid_pack" | "laggard" | "wildcard";
  p_participate: number;
  capacity_mw: [number, number][];
  floor_p10: number;
  floor_p50: number;
  floor_p90: number;
  why: string[];
  sources: string[];
};
export type Snapshot = { id: string; regime: string; seed: number; n_draws: number; profiles: RivalProfile[]; sha256: string };
export type RivalResult = { seed: number; shift_inr_per_kwh: number; rivals: number; snapshots: Record<string, Snapshot> };

export type Meaning = { title: string; what: string; for_us: string };
export type TenderFact = {
  field: string;
  value: unknown;
  unit: string;
  clause: string;
  pdf_page: number;
  printed_page: number | null;
  quote: string;
  verified: boolean;
  source: string;
  meaning?: Meaning;
  id?: number;
  confirmed?: boolean;
  unusual?: boolean;
};
export type TenderPlain = { sections: { heading: string; text: string }[]; unusual: TenderFact[]; facts: number };
export type TenderResult = { pages: number; facts: TenderFact[]; unusual_clauses: TenderFact[]; verified: number; sources: Record<string, number>; cost_usd: number };

export type Scenario = { id: string; name: string; document_id: string; overrides: Record<string, unknown>; rival_run_id: string | null; source: string; created_at: string };
export type ChatReply = { answer: string; scenario_id: string | null; run_id: string | null; grounded: string[]; ungrounded: string[]; cost_usd: number };
export type ReplayEvent = Record<string, unknown> & { minute: number; type: string };
export type Replay = { snapshot_id: string; draw: number; events: ReplayEvent[] };
export type LlmSetting = { mode: string; source: string; unlockable: boolean; model: string };
export type Observation = { minute: number; bidder: string; tariff: number };
export type Pace = {
  bidder: string;
  bids: number;
  last_tariff: number;
  paise_per_minute: number;
  projected_at_close: number | null;
  below_record: boolean;
  note: string;
};
export type LiveRead = {
  minutes_left: number;
  l1: number | null;
  band_ceiling: number | null;
  in_band: boolean | null;
  survivors: number;
  of: number;
  matched: boolean;
  ladder: LadderPoint[];
  recommendation: Recommendation;
  action: "hold" | "cut" | "walk away";
  cut_to: number | null;
  at_our_price: LadderPoint;
  best: LadderPoint | null;
  why: string[];
  pace: Pace[];
  caveats: string[];
  snapshot_id: string;
};
export type Requirement = { key: string; title: string; how: string; required: boolean };
export type UploadRefusal = { message: string; missing: string[]; template: string };
export type MapCandidate = { cell: string; label: string; score: number; evidence: string[]; is_formula: boolean; value: number | null };
export type MapRole = {
  role: string;
  title: string;
  required: boolean;
  cell: string | null;
  label: string;
  confidence: number;
  evidence: string[];
  alternatives: MapCandidate[];
  source: "rules" | "llm" | "user";
  ambiguous: boolean;
  unit?: string;
};
export type ModelMap = {
  document_id: string;
  sha256: string;
  rules_version: number;
  status: "confirmed" | "proposed" | "refused";
  confirmed_by: string | null;
  threshold: number;
  roles: MapRole[];
  missing_required: string[];
  queued: string[];
  probe?: { engine_ok: boolean; evaluations: number; pair: [string, string] | null; tariff_move?: number } | null;
  quality?: MapQuality;
};
export type MapQuality = {
  roles_total: number;
  roles_found: number;
  roles_sure: number;
  roles_by_user: number;
  drivers_ranked: number;
  unnamed_drivers: { cell: string; label: string; swing: number | null }[];
  formulas_matched: number | null;
  formulas_compared: number | null;
  probe: boolean;
};
export type RiskRange = { role: string; cell: string; label: string; unit: string; base: number; low: number; high: number; source: string; slope: number | null };
export type RiskRow = { tariff: number; p_hurdle: number; irr_p10: number; irr_p50: number; irr_p90: number; p_win_and_hurdle: number | null };
export type RiskReport = {
  available: boolean;
  why?: string;
  hurdle: number;
  confidence: number;
  ranges: RiskRange[];
  fixed: { role: string; title: string; cell: string | null; confidence: number }[];
  surface: { base_irr: number | null; max_abs_error: number | null; corners: Record<string, { exact: number | null; surface: number | null; error: number | null }> };
  by_tariff: RiskRow[];
  risk_walk_away: number | null;
  point_walk_away: number | null;
  at_entry: RiskRow | null;
  at_walk_away: RiskRow | null;
  draws: number;
  seed: number;
};
export type AssumptionRow = { id: string; assumption: string; value: string; source: string; used_by: string; change_in: string };

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...init });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail ?? `${res.status} ${res.statusText}`);
  }
  return res.json() as Promise<T>;
}

const post = <T,>(path: string, body: unknown) => call<T>(path, { method: "POST", body: JSON.stringify(body) });

export const api = {
  health: () => call<Health>("/health"),
  agents: () => call<Agent[]>("/api/agents"),
  documents: () => call<Doc[]>("/api/documents"),
  runs: (query = "limit=40") => call<Run[]>(`/api/runs?${query}`),
  run: (id: string) => call<Run>(`/api/runs/${id}`),
  latestRun: async (kind: string, documentId?: string) => {
    // A what-if reruns the engine for its scenario; the base line is the latest run without overrides.
    const q = `kind=${kind}&status=succeeded&limit=50` + (documentId ? `&document_id=${documentId}` : "");
    const rows = await call<Run[]>(`/api/runs?${q}`);
    return rows.find((r) => !r.params?.scenario_id && !r.params?.overrides) ?? null;
  },
  startRun: (kind: string, document_id: string | null, params: Record<string, unknown> = {}) =>
    post<Run>("/api/runs", { kind, document_id, params }),
  brief: (docId: string) => call<Brief>(`/api/brief/${docId}`),
  findings: (docId: string) => call<Findings>(`/api/workbooks/${docId}/findings`),
  drivers: (docId: string) => call<{ drivers: Driver[] }>(`/api/workbooks/${docId}/drivers`),
  replay: (docId: string, draw: number, open: number, floor: number, regime: string) =>
    call<Replay>(`/api/replay/${docId}?draw=${draw}&open=${open}&floor=${floor}&regime=${regime}`),
  scenarios: () => call<Scenario[]>("/api/scenarios"),
  chat: (message: string, document_id?: string) => post<ChatReply>("/api/chat", { message, document_id }),
  assumptions: () => call<{ rows: AssumptionRow[]; count: number }>("/api/assumptions"),
  createScenario: (name: string, document_id: string, overrides: Record<string, unknown>) =>
    post<Scenario>("/api/scenarios", { name, document_id, overrides, source: "ui" }),
  runScenario: (id: string) => post<Run>(`/api/scenarios/${id}/run`, {}),
  live: (docId: string, body: { observations: Observation[]; our_price: number; minutes_left: number; our_rank: number | null; assume_pace_holds: boolean }) =>
    post<LiveRead>(`/api/live/${docId}`, body),
  llmSetting: () => call<LlmSetting>("/api/settings/llm"),
  setLlm: (secret: string) => post<LlmSetting>("/api/settings/llm", { secret }),
  clearLlm: () => call<LlmSetting>("/api/settings/llm", { method: "DELETE" }),
  tenderPlain: () => call<TenderPlain>("/api/tender/plain"),
  requirements: () => call<{ requirements: Requirement[]; download: string }>("/api/template/requirements"),
  map: (docId: string) => call<ModelMap>(`/api/workbooks/${docId}/map`),
  confirmMap: (docId: string, overrides: Record<string, string>) => post<ModelMap>(`/api/workbooks/${docId}/map/confirm`, { overrides }),
  proposeMap: (docId: string) => post<ModelMap>(`/api/workbooks/${docId}/map/propose`, {}),
  confirmFact: (factId: number, confirmed: boolean) => post<TenderFact>(`/api/tender/facts/${factId}/confirm`, { confirmed }),
  tenderFacts: () => call<{ facts: TenderFact[]; count: number; runs: string[] }>("/api/tender/facts"),
  risk: (docId: string, ranges?: Record<string, [number, number]>) =>
    ranges && Object.keys(ranges).length ? post<RiskReport>(`/api/workbooks/${docId}/risk`, { ranges }) : call<RiskReport>(`/api/workbooks/${docId}/risk`),
  goalSeek: (docId: string, variable: string, target: string, targetValue: number) =>
    post<GoalSeek>(`/api/workbooks/${docId}/goal-seek`, { variable, target, target_value: targetValue }),
  upload: async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch("/api/documents", { method: "POST", body: form });
    if (!res.ok) {
      const detail = (await res.json().catch(() => ({}))).detail;
      // A refusal against the template comes back structured, so the screen can show a proper message.
      if (detail && typeof detail === "object") throw new UploadRefused(detail as UploadRefusal);
      throw new Error(typeof detail === "string" ? detail : res.statusText);
    }
    return res.json();
  },
};

export class UploadRefused extends Error {
  refusal: UploadRefusal;
  constructor(refusal: UploadRefusal) {
    super(refusal.message);
    this.refusal = refusal;
  }
}

export const inr = (v: number | null | undefined, digits = 2) => (v == null ? "n/a" : `₹${v.toFixed(digits)}`);
export const pct = (v: number | null | undefined, digits = 0) => (v == null ? "n/a" : `${(v * 100).toFixed(digits)}%`);
export const paise = (v: number) => {
  const p = Math.abs(v * 100) < 0.05 ? 0 : v * 100;
  return `${p > 0 ? "+" : ""}${p.toFixed(1)} paise`;
};
