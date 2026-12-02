import { useEffect, useState } from "react";
import { type ModelMap, type MapRole, api, pct } from "./api";

// How the app read the model, role by role, with the evidence; a person confirms or overrides.
// Nothing here computes a bid number: it only shows the map the API extracted and sends back picks.

const OTHER = "__other__";

export function MapConfirm({ docId, map, onChanged }: { docId: string; map: ModelMap; onChanged: () => void }) {
  const [picks, setPicks] = useState<Record<string, string>>({});
  const [other, setOther] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(map.status !== "confirmed");
  useEffect(() => {
    setPicks({});
    setOther({});
    setShowAll(map.status !== "confirmed");
  }, [map.sha256, map.status, map.confirmed_by]);

  const overrides = (): Record<string, string> => {
    const out: Record<string, string> = {};
    for (const [role, v] of Object.entries(picks)) {
      const cell = v === OTHER ? (other[role] ?? "").trim() : v;
      const current = map.roles.find((r) => r.role === role)?.cell ?? "";
      if (cell && cell !== current) out[role] = cell;
    }
    return out;
  };
  const confirm = async () => {
    setBusy(true);
    setNote(null);
    try {
      const res = await api.confirmMap(docId, overrides());
      setNote(res.queued.length ? "Confirmed. The Auditor and the Engine are now running on this reading." : "Confirmed.");
      onChanged();
    } catch (e) {
      setNote((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const readAgain = async () => {
    setBusy(true);
    try {
      await api.proposeMap(docId);
      setNote("Read again.");
      onChanged();
    } catch (e) {
      setNote((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const unsure = map.roles.filter((r) => r.required && r.confidence < map.threshold);
  const shown = showAll ? map.roles : map.roles.filter((r) => r.required || r.confidence < map.threshold || r.source === "user");
  const headline =
    map.status === "refused"
      ? `Cannot read this model: missing ${map.missing_required.join(" and ")}.`
      : map.status === "proposed"
        ? `Needs your confirmation: ${unsure.length} close call${unsure.length === 1 ? "" : "s"} marked below.`
        : map.confirmed_by === "user"
          ? "Confirmed by you."
          : "Confirmed by the rules: every required cell found with a sure match.";

  return (
    <div className={`mapbox mapbox-${map.status}`}>
      <p className="map-head"><b>How we read this model.</b> {headline}</p>
      <table className="map">
        <thead><tr><th>Role</th><th>Cell</th><th>Label on the sheet</th><th className="num">Sure</th><th>Why</th></tr></thead>
        <tbody>
          {shown.map((r) => <Row key={r.role} r={r} threshold={map.threshold} pick={picks[r.role]} other={other[r.role] ?? ""} onPick={(v) => setPicks((p) => ({ ...p, [r.role]: v }))} onOther={(v) => setOther((o) => ({ ...o, [r.role]: v }))} />)}
        </tbody>
      </table>
      <p className="levers">
        <button onClick={confirm} disabled={busy || map.status === "refused"}>{Object.keys(overrides()).length ? "Confirm with my changes" : map.status === "confirmed" ? "Confirm again" : "Confirm this reading"}</button>
        <button className="ghost" onClick={readAgain} disabled={busy}>Read again</button>
        <button className="ghost" onClick={() => setShowAll((s) => !s)}>{showAll ? "Show only what matters" : `Show all ${map.roles.length} roles`}</button>
        <span className="note">Rules v{map.rules_version}. A pick you make is final and saved for this file.</span>
      </p>
      {note && <p className="note">{note}</p>}
    </div>
  );
}

function Row({ r, threshold, pick, other, onPick, onOther }: { r: MapRole; threshold: number; pick?: string; other: string; onPick: (v: string) => void; onOther: (v: string) => void }) {
  const [why, setWhy] = useState(false);
  const sure = r.confidence >= threshold || r.source === "user";
  const options = [r.cell, ...r.alternatives.map((a) => a.cell)].filter((c): c is string => !!c);
  return (
    <tr className={sure ? "" : "map-unsure"}>
      <td>{r.title}{r.required && <span className="tag">required</span>}</td>
      <td>
        <select value={pick ?? r.cell ?? ""} onChange={(e) => onPick(e.target.value)} aria-label={`Cell for ${r.title}`}>
          {options.map((c) => <option key={c} value={c}>{c}</option>)}
          {!r.cell && <option value="">not found</option>}
          <option value={OTHER}>another cell…</option>
        </select>
        {pick === OTHER && <input value={other} onChange={(e) => onOther(e.target.value)} placeholder="Sheet!C12" aria-label={`Other cell for ${r.title}`} />}
      </td>
      <td className="what">{r.label || "—"}{r.unit && <div className="note">{r.unit}</div>}</td>
      <td className="num"><span className={`sure sure-${sure ? "yes" : "no"}`}>{pct(r.confidence)}</span>{r.source === "user" ? " you" : ""}</td>
      <td className="what">
        <button className="link" onClick={() => setWhy((w) => !w)}>{why ? "hide" : "why"}</button>
        {why && <ul className="why">{r.evidence.map((e) => <li key={e}>{e}</li>)}{r.alternatives.map((a) => <li key={a.cell}>runner-up {a.cell} ({a.label || "no label"}, {pct(a.score)})</li>)}</ul>}
      </td>
    </tr>
  );
}
