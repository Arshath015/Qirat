import { FormEvent, useState } from "react";
import { Link, Navigate, Route, Routes } from "react-router-dom";
import { jewellerAuth } from "./api";
import Approval from "./pages/Approval";
import Chat from "./pages/Chat";
import Queue from "./pages/Queue";
import Rates from "./pages/Rates";
import Trace from "./pages/Trace";

function Login({ onDone }: { onDone: () => void }) {
  const [token, setToken] = useState("");
  const [name, setName] = useState(jewellerAuth.name);
  function submit(e: FormEvent) {
    e.preventDefault();
    jewellerAuth.set(token.trim(), name.trim() || "jeweller");
    onDone();
  }
  return (
    <form className="form narrow" onSubmit={submit}>
      <h1>Jeweller sign-in</h1>
      <label>Your name<input value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" /></label>
      <label>Access token<input type="password" required value={token} onChange={(e) => setToken(e.target.value)} autoComplete="current-password" /></label>
      <button type="submit" className="primary">Sign in</button>
    </form>
  );
}

function JewellerArea() {
  const [, bump] = useState(0);
  if (!jewellerAuth.token) return <Login onDone={() => bump((n) => n + 1)} />;
  return (
    <>
      <nav className="tabs" aria-label="Jeweller">
        <Link to="/jeweller">Approvals</Link>
        <Link to="/jeweller/rates">Gold rate</Link>
        <button type="button" className="link" onClick={() => { jewellerAuth.clear(); bump((n) => n + 1); }}>Sign out</button>
      </nav>
      <Routes>
        <Route index element={<Queue />} />
        <Route path="quotes/:quoteId" element={<Approval />} />
        <Route path="rates" element={<Rates />} />
        <Route path="cases/:caseId/trace" element={<Trace />} />
      </Routes>
    </>
  );
}

export default function App() {
  return (
    <div className="shell">
      <header className="top"><Link to="/" className="brand">Qirat</Link><Link to="/jeweller">Jeweller</Link></header>
      <main>
        <Routes>
          <Route path="/" element={<Chat />} />
          <Route path="/jeweller/*" element={<JewellerArea />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}
