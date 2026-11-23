import { useState } from "react";
import { Link } from "react-router-dom";
import { Json, range } from "../api";
import Icon from "./Icon";

const STATUS: Record<string, { label: string; tone: string }> = {
  pending_approval: { label: "Awaiting your decision", tone: "warn" }, approved: { label: "Approved", tone: "ok" }, sent: { label: "Sent to the customer", tone: "ok" },
  accepted: { label: "Accepted by the customer", tone: "ok" }, rejected: { label: "Not offered", tone: "bad" }, superseded: { label: "Not chosen by the customer", tone: "" },
};

const ACK_TEXT: Record<string, string> = {
  "unconfirmed:karat": "the karat is unconfirmed", "low_confidence:karat": "the karat is low confidence", "unconfirmed:size": "the size is unconfirmed", size_unconfirmed: "size to be confirmed",
  "unconfirmed:stones": "the stone details are unconfirmed", "unconfirmed:piece_type": "the piece type is unconfirmed",
};

const flagLabel = (f: string) => f.replace(/[:_]/g, " ");
const flagTone = (f: string) => (f.startsWith("over_budget") || f.startsWith("unsupported") || f.startsWith("implausible") ? "bad" : "warn");

/**
 * A custom quote and a stock-piece quote prepared together for one case: both options side by side, decided together.
 * The jeweller approves one, both or neither; whatever is approved is what the customer receives.
 */
export default function BundlePanel({ bundle, quoteId, busy, onDecide }: {
  bundle: Json; quoteId: string; busy: boolean; onDecide: (approve: string[], acknowledged: string[], rejectReason?: string) => void;
}) {
  const options = bundle.options as Json[];
  const pending = bundle.status === "pending";
  const [selected, setSelected] = useState<Record<string, boolean>>({ custom: true, stock: true });
  const [acked, setAcked] = useState<string[]>([]);
  const [reason, setReason] = useState("");

  const chosen = options.filter((o) => selected[o.option as string]).map((o) => o.option as string);
  const needed = Array.from(new Set(options.filter((o) => selected[o.option as string]).flatMap((o) => o.ack_required as string[])));
  const ready = needed.every((f) => acked.includes(f));
  const stock = options.find((o) => o.option === "stock");
  const karats = bundle.kind === "karats";  // the same piece in two karats: no stock piece, each option is named by its karat

  return (
    <section className="card bundle" aria-label={karats ? "Karat options" : "Custom and stock options"}>
      <header>
        <h2>{karats ? `${options.map((o) => o.label).join(" and ")} options` : "Custom and stock options"}</h2>
        <span className={`badge dot ${pending ? "warn" : "ok"}`}>{pending ? "Decide together" : `Decided${bundle.decided_by ? ` by ${bundle.decided_by}` : ""}`}</span>
      </header>
      <div className="body">
        <p className="muted small" style={{ marginTop: 0 }}>
          {karats ? "The customer asked to see the same piece in two karats." : "The customer asked to compare a custom piece with a piece from stock."} {pending
            ? "Approve one, both or neither: whatever you approve is sent to the customer, and if both are sent they choose."
            : "This decision has been made."}
        </p>
        <div className="bundle-options">
          {options.map((o) => {
            const st = STATUS[o.status as string] ?? { label: o.status as string, tone: "" };
            const isStock = o.option === "stock" && !karats;
            return (
              <article key={o.quote_id as string} className={`bundle-opt${o.quote_id === quoteId ? " current" : ""}`} data-option={o.option as string}>
                <div className="opt-head">
                  <strong>{isStock ? `Stock piece: ${(o.name_en as string) ?? o.sku}` : karats ? `${o.label as string} gold` : "Custom estimate"}</strong>
                  <span className={`badge dot ${st.tone}`}>{st.label}</span>
                </div>
                {isStock && (o.image_url ? <img src={o.image_url as string} alt={`Stock piece ${o.sku}`} className="opt-photo" /> : <div className="opt-photo empty muted small">No photo</div>)}
                <div className="opt-price"><small>AED</small> {range(o.total_low, o.total_high)}</div>
                {(o.facts as string[] | undefined)?.length ? <ul className="opt-facts">{(o.facts as string[]).map((f) => <li key={f}>{f}</li>)}</ul> : null}
                <div className="muted small">{isStock ? `${o.sku} · exact price, VAT included` : "Estimate: the final weight is confirmed by the jeweller"}</div>
                {(o.flags as string[]).filter((f) => !f.startsWith("bundle:")).length > 0 && (
                  <div>{(o.flags as string[]).filter((f) => !f.startsWith("bundle:")).map((f) => <span key={f} className={`badge ${flagTone(f)}`} style={{ margin: "2px 4px 2px 0" }}>{flagLabel(f)}</span>)}</div>
                )}
                {pending && (
                  <label className="opt-pick">
                    <input type="checkbox" checked={!!selected[o.option as string]} onChange={(e) => setSelected({ ...selected, [o.option as string]: e.target.checked })} />
                    <span>Approve this option</span>
                  </label>
                )}
                {o.quote_id !== quoteId && <Link to={`/jeweller/quotes/${o.quote_id}`} className="small">View this quote's details</Link>}
              </article>
            );
          })}
        </div>
        {pending && needed.length > 0 && (
          <fieldset className="ack" style={{ border: "none", padding: 0, margin: "12px 0 0" }}>
            <legend className="small"><strong>The customer never confirmed these price-driving details. Acknowledge each one to approve:</strong></legend>
            {needed.map((f) => (
              <label key={f} className="small" style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <input type="checkbox" checked={acked.includes(f)} onChange={(e) => setAcked(e.target.checked ? [...acked, f] : acked.filter((x) => x !== f))} />
                <span>{ACK_TEXT[f] ?? f}</span>
              </label>
            ))}
          </fieldset>
        )}
        {pending && (
          <div className="row" style={{ marginTop: 14, flexWrap: "wrap" }}>
            <input className="reason" aria-label="Reason for not offering" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason, if neither is offered (optional)" style={{ maxWidth: 300 }} />
            <span className="grow" />
            <button type="button" className="btn danger" disabled={busy} onClick={() => onDecide([], [], reason || undefined)}><Icon name="x" /> Offer neither</button>
            <button type="button" className="btn success" disabled={busy || chosen.length === 0 || !ready} onClick={() => onDecide(chosen, acked, reason || undefined)}>
              <Icon name="check" /> {chosen.length === 2 ? "Approve both and send" : chosen.length === 1 ? `Approve the ${karats ? (options.find((o) => o.option === chosen[0])?.label as string) : chosen[0]} option and send` : "Choose an option to approve"}
            </button>
          </div>
        )}
        {!pending && stock && <p className="muted small" style={{ marginBottom: 0 }}>The customer receives only the options that were approved.</p>}
      </div>
    </section>
  );
}
