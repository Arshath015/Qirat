import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, Json, jewellerApi, range } from "../api";

export default function Queue() {
  const [data, setData] = useState<Json | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try { setData(await jewellerApi.queue()); setError(""); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not load the queue."); }
  }, []);

  useEffect(() => {
    void load();
    const t = setInterval(load, 10000);
    return () => clearInterval(t);
  }, [load]);

  if (error) return <p role="alert" className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  const pending = data.pending as Json[];
  const attention = data.needs_attention as Json[];

  return (
    <div>
      <h1>Approval queue</h1>
      {pending.length === 0 && <p className="muted">Nothing is waiting for approval.</p>}
      <ul className="queue">
        {pending.map((q) => (
          <li key={q.quote_id}>
            <Link to={`/jeweller/quotes/${q.quote_id}`}><strong>{q.quote_id}</strong></Link>
            <span>{q.kind === "exact" ? "exact" : "estimate"} · AED {range(q.total_low, q.total_high)}</span>
            {q.flags.length > 0 && <span className="flag">⚑ {q.flags.join(", ")}</span>}
          </li>
        ))}
      </ul>
      {attention.length > 0 && (
        <>
          <h2>Needs attention</h2>
          <ul className="queue">
            {attention.map((c) => (
              <li key={c.case_id}>
                <Link to={`/jeweller/cases/${c.case_id}/trace`}><strong>{c.case_id}</strong></Link>
                <span>{c.price_failure ?? c.escalation}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
