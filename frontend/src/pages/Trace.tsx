import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, Json, jewellerApi } from "../api";

export default function Trace() {
  const { caseId = "" } = useParams();
  const [steps, setSteps] = useState<Json[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    jewellerApi.trace(caseId).then((r) => setSteps(r.steps)).catch((e) => setError(e instanceof ApiError ? e.message : "Could not load the trace."));
  }, [caseId]);

  const totals = useMemo(() => {
    const s = steps ?? [];
    return {
      steps: s.length,
      ms: Math.round(s.reduce((n, x) => n + (x.latency_ms ?? 0), 0)),
      llm: s.filter((x) => x.decided_by === "llm").length,
      fallback: s.filter((x) => x.decided_by === "fallback").length,
      errors: s.filter((x) => x.error).length,
    };
  }, [steps]);

  if (error) return <p role="alert" className="error">{error}</p>;
  if (!steps) return <p className="muted">Loading…</p>;

  return (
    <div>
      <p><Link to="/jeweller">← Queue</Link></p>
      <h1>Trace {caseId}</h1>
      <p className="muted" data-testid="totals">
        {totals.steps} steps · {totals.ms} ms in tools · {totals.llm} chosen by the LLM · {totals.fallback} fell back to the default · {totals.errors} errors
      </p>
      <ol className="trace">
        {steps.map((s) => (
          <li key={s.step} className={s.error ? "failed" : ""}>
            <details>
              <summary>
                <span className="n">{s.step}</span> <strong>{s.tool}</strong>
                <span className={`chip by-${s.decided_by}`}>{s.decided_by}</span>
                {s.confidence !== null && s.confidence !== undefined && <span className="chip">confidence {Math.round(s.confidence * 100)}%</span>}
                {s.latency_ms !== null && <span className="muted"> {s.latency_ms} ms</span>}
                {s.summary && <span className="muted"> · {s.summary}</span>}
              </summary>
              {s.reason && <p className="muted">Why: {s.reason}</p>}
              {s.error && <p className="error">{s.error}</p>}
              <h4>Input</h4><pre>{JSON.stringify(s.input, null, 2)}</pre>
              <h4>Output</h4><pre>{JSON.stringify(s.output, null, 2)}</pre>
            </details>
          </li>
        ))}
      </ol>
    </div>
  );
}
