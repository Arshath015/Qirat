import { aed, Json, range } from "../api";
import Icon from "../components/Icon";

const OVERALL: Record<string, { label: string; tone: string }> = {
  close: { label: "Close to the customer's request", tone: "ok" },
  differs: { label: "Differs from the request", tone: "warn" },
  away: { label: "Away from the request", tone: "bad" },
};
const MARK: Record<string, { icon: "check" | "alert" | "clock"; word: string }> = {
  match: { icon: "check", word: "matches" }, differs: { icon: "alert", word: "differs" }, unknown: { icon: "clock", word: "to confirm" },
};

/** Before approving: does this quote (an original, a re-priced version or a stock swap) match what the customer asked for? */
export default function FitCard({ fit, total }: { fit: Json; total: { low: string; high: string } }) {
  const o = OVERALL[fit.overall as string] ?? OVERALL.close;
  const b = fit.budget as Json | null;
  const checks = (fit.checks ?? []) as Json[];
  if (!b && checks.length === 0) return null;
  const bt = b?.status === "within" ? "ok" : b?.status === "may_exceed" ? "warn" : "bad";
  return (
    <section className="card fit" aria-label="Fit to the customer's request">
      <header><h2>Fit to the customer's request</h2><span className={`badge dot ${o.tone}`}>{o.label}</span></header>
      <div className="body">
        {b && (
          <div className={`fit-budget ${bt}`} role="status">
            <div><span className="muted small">Customer's budget</span><strong>AED {aed(b.budget)}</strong></div>
            <div><span className="muted small">This quote</span><strong>AED {range(total.low, total.high)}</strong></div>
            <div className="fit-verdict">
              {b.status === "within" && <><Icon name="check" /> Within the budget</>}
              {b.status === "may_exceed" && <><Icon name="alert" /> May go over the budget by up to AED {aed(b.over_by)} ({b.over_pct}%)</>}
              {b.status === "over" && <><Icon name="alert" /> Over the budget by AED {aed(b.over_by)} ({b.over_pct}%)</>}
            </div>
            {b.flex && <div className="muted small fit-flex">The customer says the budget is {b.flex === "flexible" ? "flexible: there is some room" : "fixed: they do not want to go over it"}.</div>}
          </div>
        )}
        {checks.length > 0 && (
          <table className="fit-table">
            <thead><tr><th>Detail</th><th>Customer asked</th><th>This quote</th><th /></tr></thead>
            <tbody>
              {checks.map((c) => {
                const m = MARK[c.status as string] ?? MARK.unknown;
                return (
                  <tr key={c.field as string} className={c.status === "differs" ? "flagged" : ""}>
                    <td>{c.label as string}</td><td>{c.wanted as string}</td><td>{(c.got as string) ?? <em className="muted">not set</em>}</td>
                    <td className={`fit-mark ${c.status as string}`}><Icon name={m.icon} label={m.word} /></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
