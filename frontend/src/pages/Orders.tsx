import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, aed, Json, jewellerApi, range } from "../api";
import Icon from "../components/Icon";
import { useToast } from "../components/Toast";
import { when } from "./History";

const STEPS: { id: string; label: string }[] = [
  { id: "open", label: "New order" }, { id: "in_progress", label: "In the workshop" }, { id: "ready", label: "Ready" }, { id: "delivered", label: "Delivered" },
];

/** Workshop orders: every accepted quote becomes an order the jeweller moves from new to delivered. */
export default function Orders() {
  const [data, setData] = useState<Json | null>(null);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("all");
  const toast = useToast();

  const load = useCallback(async () => {
    try { setData(await jewellerApi.orders()); setError(""); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not load the orders."); }
  }, []);
  useEffect(() => { void load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);

  async function move(o: Json, status: string) {
    try { await jewellerApi.setOrderStatus(o.id as string, status); toast(status === "ready" || status === "delivered" ? `${o.id} marked ${status}: the customer was told` : `${o.id} moved`); await load(); }
    catch (e) { toast(e instanceof ApiError ? e.message : "Could not update the order.", "bad"); }
  }

  const items = (data?.items ?? []) as Json[];
  const counts = (data?.counts ?? {}) as Record<string, number>;
  const shown = filter === "all" ? items : items.filter((i) => i.status === filter);

  return (
    <div>
      <div className="page-head"><div><h1>Orders</h1><p>Every quote a customer accepts becomes a workshop order. Move it along and the customer is told when it is ready.</p></div></div>
      {error && <p role="alert" className="error" style={{ marginBottom: 12 }}>{error}</p>}
      <div className="kpis">
        {STEPS.map((s) => <div className="kpi" key={s.id}><div className="label">{s.label}</div><div className="value">{counts[s.id] ?? 0}</div><div className="note">{s.id === "open" ? "Waiting to start" : s.id === "in_progress" ? "Being made" : s.id === "ready" ? "Awaiting collection" : "Handed over"}</div></div>)}
      </div>
      <div className="chips" role="group" aria-label="Filter by status" style={{ marginBottom: 16 }}>
        {[{ id: "all", label: "All" }, ...STEPS].map((s) => (
          <button key={s.id} type="button" className={`chip-btn${filter === s.id ? " primary" : ""}`} aria-pressed={filter === s.id} onClick={() => setFilter(s.id)}>
            {s.label} <span className="muted">{s.id === "all" ? items.length : counts[s.id] ?? 0}</span>
          </button>
        ))}
      </div>

      {data && shown.length === 0 && <div className="card"><div className="body empty"><p>{items.length === 0 ? "No orders yet. They appear here when a customer accepts a quote." : "Nothing in this stage."}</p></div></div>}
      <div className="orders">
        {shown.map((o) => {
          const idx = STEPS.findIndex((s) => s.id === o.status);
          return (
            <article key={o.id as string} className="order card">
              <div className="order-photo">{o.image_url ? <img src={o.image_url as string} alt={o.piece as string} /> : <div className="piece-noimg"><Icon name={o.has_photo ? "image" : "gem"} /><span>{o.kind === "custom" ? "Made to order" : "No photo"}</span></div>}</div>
              <div className="order-body">
                <div className="row between">
                  <div><code className="chip">{o.id as string}</code> <span className={`badge ${o.kind === "stock" ? "info" : "gold"}`}>{o.kind === "stock" ? `Stock · ${o.sku}` : "Custom piece"}</span></div>
                  <span className="muted small">{when(o.created_at as string)}</span>
                </div>
                <h3>{o.piece as string}</h3>
                <p className="muted small order-req">“{o.request as string}”</p>
                <div className="order-meta">
                  <span><strong>AED {o.total_low ? range(o.total_low, o.total_high) : "n/a"}</strong>{o.kind === "custom" ? " (estimate)" : ""}</span>
                  {o.weight_g && <span>{aed(o.weight_g)} g</span>}
                  <Link to={`/jeweller/quotes/${o.quote_id}`} className="small">Quote {o.quote_id as string}</Link>
                  <Link to={`/jeweller/cases/${o.case_id}/trace`} className="small">Case {o.case_id as string}</Link>
                </div>
                <ol className="steps" aria-label="Order progress">
                  {STEPS.map((s, i) => (
                    <li key={s.id} className={i < idx ? "done" : i === idx ? "now" : ""}><span className="dot">{i < idx ? <Icon name="check" /> : i + 1}</span>{s.label}</li>
                  ))}
                </ol>
                <div className="row">
                  {idx < STEPS.length - 1 && <button type="button" className="btn primary sm" onClick={() => void move(o, STEPS[idx + 1].id)}>Mark as {STEPS[idx + 1].label.toLowerCase()}</button>}
                  {idx > 0 && <button type="button" className="btn ghost sm" onClick={() => void move(o, STEPS[idx - 1].id)}>Back a step</button>}
                </div>
              </div>
            </article>
          );
        })}
      </div>
    </div>
  );
}
