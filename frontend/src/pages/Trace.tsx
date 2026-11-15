import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, Json, jewellerApi } from "../api";

export default function Trace() {
  const { caseId = "" } = useParams();
  const [steps, setSteps] = useState<Json[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    jewellerApi.trace(caseId).then((r) => setSteps(r.steps)).catch((e) => setError(e instanceof ApiError ? e.message : "Could not load the trace."));
  }, [caseId]);

  if (error) return <p role="alert" className="error">{error}</p>;
  if (!steps) return <p className="muted">Loading…</p>;

  return (
    <div>
      <p><Link to="/jeweller">← Queue</Link></p>
      <h1>Trace {caseId}</h1>
      <ol className="trace">
        {steps.map((s) => (
          <li key={s.step} className={s.error ? "failed" : ""}>
            <details>
              <summary>
                <span className="n">{s.step}</span> <strong>{s.tool}</strong>
                <span className={`chip by-${s.decided_by}`}>{s.decided_by}</span>
                {s.confidence !== null && <span className="chip">confidence {Math.round(s.confidence * 100)}%</span>}
                {s.latency_ms !== null && <span className="muted"> {s.latency_ms} ms</span>}
                {s.error && <span className="error"> {s.error}</span>}
              </summary>
              {s.reason && <p className="muted">Why: {s.reason}</p>}
              <h4>Input</h4><pre>{JSON.stringify(s.input, null, 2)}</pre>
              <h4>Output</h4><pre>{JSON.stringify(s.output, null, 2)}</pre>
            </details>
          </li>
        ))}
      </ol>
    </div>
  );
}
