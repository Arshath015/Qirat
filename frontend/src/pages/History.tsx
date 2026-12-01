import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, Json, jewellerApi, range } from "../api";

const STATUS: Record<string, { label: string; tone: string }> = {
  approved: { label: "Approved", tone: "ok" }, sent: { label: "Sent", tone: "ok" }, accepted: { label: "Accepted", tone: "ok" },
  rejected: { label: "Rejected", tone: "bad" }, customer_declined: { label: "Customer declined", tone: "bad" },
  superseded: { label: "Superseded", tone: "" },
};
const FILTERS = ["all", "sent", "accepted", "approved", "rejected", "customer_declined", "superseded"] as const;

/** The server stores naive UTC timestamps. */
export function when(ts: string): string {
  const d = new Date(ts.endsWith("Z") ? ts : `${ts}Z`);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleString([], { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

export default function History() {
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("all");
  const [data, setData] = useState<Json | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    setError("");
    jewellerApi.history(filter === "all" ? undefined : filter)
      .then((d) => live && setData(d))
      .catch((e) => live && setError(e instanceof ApiError ? e.message : "Could not load the history."));
    return () => { live = false; };
  }, [filter]);

  const items = (data?.items ?? []) as Json[];
  const counts = (data?.counts ?? {}) as Record<string, number>;
  const total = Object.values(counts).reduce((a, b) => a + b, 0);

  return (
    <div>
      <div className="page-head"><h1>History</h1><span className="muted">Every quote that has been decided, sent or replaced</span></div>
      <div className="chips" role="group" aria-label="Filter by status" style={{ marginBottom: 14 }}>
        {FILTERS.map((f) => (
          <button key={f} type="button" className={`chip-btn${filter === f ? " primary" : ""}`} aria-pressed={filter === f} onClick={() => setFilter(f)}>
            {f === "all" ? "All" : STATUS[f].label} <span className="muted">{f === "all" ? total : counts[f] ?? 0}</span>
          </button>
        ))}
      </div>
      {error && <p role="alert" className="error">{error}</p>}
      {data && items.length === 0 && !error && <div className="card"><div className="body"><p className="muted">No quotes here yet.</p></div></div>}
      {items.length > 0 && (
        <div className="card flush">
          <table>
            <thead><tr><th>Date</th><th>Quote</th><th>Piece</th><th className="num">Total (AED)</th><th>Status</th><th>By</th></tr></thead>
            <tbody>
              {items.map((q) => {
                const st = STATUS[q.status as string] ?? { label: q.status as string, tone: "" };
                return (
                  <tr key={q.quote_id as string}>
                    <td>{when(q.date as string)}</td>
                    <td><Link to={`/jeweller/quotes/${q.quote_id}`}><strong>{q.quote_id as string}</strong></Link><div className="muted small">{q.case_id as string} · v{q.version as number}{q.option ? ` · ${q.option === "stock" ? "stock option" : "custom option"}` : ""}</div></td>
                    <td>{q.summary as string}</td>
                    <td className="num">{range(q.total_low, q.total_high)}</td>
                    <td><span className={`badge dot ${st.tone}`}>{st.label}</span>{q.rejected_reason ? <div className="muted small">{q.rejected_reason as string}</div> : null}</td>
                    <td>{(q.decided_by as string) ?? <span className="muted">-</span>}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
