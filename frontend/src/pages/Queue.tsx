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
  const reminders = (data.reminders ?? []) as Json[];

  async function remind(id: number, send: boolean) {
    try { await (send ? jewellerApi.sendReminder(id) : jewellerApi.dismissReminder(id)); await load(); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not update the reminder."); }
  }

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
      {reminders.length > 0 && (
        <>
          <h2>Follow-ups to send</h2>
          <ul className="queue">
            {reminders.map((r) => (
              <li key={r.reminder_id}>
                <span><strong>{r.quote_id}</strong>: {r.draft}</span>
                <span className="row">
                  <button type="button" onClick={() => remind(r.reminder_id, true)}>Send</button>
                  <button type="button" onClick={() => remind(r.reminder_id, false)}>Dismiss</button>
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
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
