import { FormEvent, useCallback, useEffect, useState } from "react";
import { ApiError, aed, Json, jewellerApi } from "../api";

export default function Rates() {
  const [rates, setRates] = useState<Json[]>([]);
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");
  const [karat, setKarat] = useState("24");
  const [value, setValue] = useState("");

  const load = useCallback(async () => {
    try { setRates((await jewellerApi.rates()).rates); setError(""); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not load rates."); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    try {
      const r = await jewellerApi.addRate(Number(karat), value);
      setMsg(`Logged ${r.rate.id}.${r.repriced?.length ? ` ${r.repriced.length} quote(s) re-priced and waiting for your approval.` : ""}`);
      setValue("");
      await load();
    } catch (err) { setMsg(""); setError(err instanceof ApiError ? err.message : "Could not save the rate."); }
  }

  return (
    <div>
      <h1>Gold rate</h1>
      <p className="muted">Enter today's rate for each karat. Each entry is appended to the log; history is never edited.</p>
      {error && <p role="alert" className="error">{error}</p>}
      {msg && <p role="status">{msg}</p>}
      <table>
        <thead><tr><th>Karat</th><th className="num">AED / g</th><th>Logged</th><th>Source</th><th>Row</th></tr></thead>
        <tbody>
          {rates.map((r) => (
            <tr key={r.id} className={r.stale ? "flagged" : ""}>
              <td>{r.karat}K</td><td className="num">{aed(r.rate_aed_per_g)}</td>
              <td>{r.effective_at.slice(0, 16).replace("T", " ")} UTC{r.stale ? " (stale)" : ""}</td>
              <td>{r.source}</td><td><code className="chip">{r.id}</code></td>
            </tr>
          ))}
        </tbody>
      </table>
      <form className="form" onSubmit={submit}>
        <label>Karat
          <select value={karat} onChange={(e) => setKarat(e.target.value)}>
            {[24, 22, 21, 18, 14, 9].map((k) => <option key={k} value={k}>{k}K</option>)}
          </select>
        </label>
        <label>Rate (AED per gram)
          <input inputMode="decimal" required value={value} onChange={(e) => setValue(e.target.value)} />
        </label>
        <button type="submit" className="primary">Log rate</button>
      </form>
    </div>
  );
}
