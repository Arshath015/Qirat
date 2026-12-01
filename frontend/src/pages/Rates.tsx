import { FormEvent, useCallback, useEffect, useState } from "react";
import { ApiError, aed, Json, jewellerApi } from "../api";
import Icon from "../components/Icon";
import { useToast } from "../components/Toast";

export default function Rates() {
  const [rates, setRates] = useState<Json[]>([]);
  const [error, setError] = useState("");
  const [karat, setKarat] = useState("24");
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  const load = useCallback(async () => {
    try { setRates((await jewellerApi.rates()).rates); setError(""); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not load rates."); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      const r = await jewellerApi.addRate(Number(karat), value);
      const n = r.repriced?.length ?? 0;
      const w = r.resumed?.length ?? 0;
      toast(`${karat}K rate logged${n ? `; ${n} quote${n > 1 ? "s" : ""} re-priced and waiting for your approval` : ""}${w ? `; ${w} waiting request${w > 1 ? "s" : ""} priced again` : ""}`);
      setValue("");
      setError("");
      await load();
    } catch (err) { setError(err instanceof ApiError ? err.message : "Could not save the rate."); }
    setBusy(false);
  }

  const anyStale = rates.some((r) => r.stale);

  return (
    <div>
      <div className="page-head"><div><h1>Gold rate</h1><p>Enter today's rate for each karat. Every entry is appended to the log; history is never edited.</p></div></div>
      {error && <p role="alert" className="error" style={{ marginBottom: 12 }}>{error}</p>}
      {anyStale && <div className="notice warn" style={{ marginBottom: 16 }}><Icon name="alert" /> Some rates are stale. New quotes are refused until a current rate is logged.</div>}

      <div className="approval-grid">
        <div className="card flush">
          <header><h2>Current rates</h2></header>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Karat</th><th className="num">AED / g</th><th>Logged (UTC)</th><th>Source</th><th>Log row</th></tr></thead>
              <tbody>
                {rates.map((r) => (
                  <tr key={r.id} className={r.stale ? "flagged" : ""}>
                    <td><strong>{r.karat}K</strong></td><td className="num">{aed(r.rate_aed_per_g)}</td>
                    <td>{r.effective_at.slice(0, 16).replace("T", " ")}{r.stale && <span className="badge warn" style={{ marginInlineStart: 8 }}>stale</span>}</td>
                    <td>{r.source}</td><td><code className="chip">{r.id}</code></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        <form className="card" onSubmit={submit}>
          <header><h2>Log a new rate</h2></header>
          <div className="body" style={{ display: "grid", gap: 14 }}>
            <label className="field">Karat
              <select value={karat} onChange={(e) => setKarat(e.target.value)}>{[24, 22, 21, 18, 14, 9].map((k) => <option key={k} value={k}>{k}K</option>)}</select>
            </label>
            <label className="field">Rate (AED per gram)
              <input inputMode="decimal" required value={value} onChange={(e) => setValue(e.target.value)} placeholder="e.g. 482.50" />
            </label>
            <p className="muted small">Quotes already sent are re-priced automatically when a karat moves past the shop's threshold; you approve each update.</p>
            <button type="submit" className="btn primary" disabled={busy}>Log rate</button>
          </div>
        </form>
      </div>
    </div>
  );
}
