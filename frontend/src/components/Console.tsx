import { FormEvent, ReactNode, useEffect, useState } from "react";
import { Link, NavLink, Outlet } from "react-router-dom";
import { jewellerApi, jewellerAuth } from "../api";
import Icon from "./Icon";

export function Brand({ sub = "Custom orders" }: { sub?: string }) {
  return (
    <Link to="/" className="brand" aria-label="Qirat home">
      <span className="mark" aria-hidden="true">Q</span>
      <span><span className="name">Qirat</span><span className="sub">{sub}</span></span>
    </Link>
  );
}

export function SignIn({ onDone }: { onDone: () => void }) {
  const [token, setToken] = useState("");
  const [name, setName] = useState(jewellerAuth.name);
  function submit(e: FormEvent) {
    e.preventDefault();
    jewellerAuth.set(token.trim(), name.trim() || "jeweller");
    onDone();
  }
  return (
    <div className="auth">
      <form className="card" onSubmit={submit}>
        <Brand sub="Jeweller console" />
        <div>
          <h1>Sign in</h1>
          <p className="muted small" style={{ marginTop: 4 }}>Review quotes, set gold rates and approve what reaches customers.</p>
        </div>
        <label className="field">Your name
          <input value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />
        </label>
        <label className="field">Access token
          <input type="password" required value={token} onChange={(e) => setToken(e.target.value)} autoComplete="current-password" />
        </label>
        <button type="submit" className="btn primary">Sign in</button>
      </form>
    </div>
  );
}

const LINKS: { to: string; label: string; icon: "clipboard" | "coin" | "clock"; end?: boolean }[] = [
  { to: "/jeweller", label: "Approvals", icon: "clipboard", end: true },
  { to: "/jeweller/history", label: "History", icon: "clock" },
  { to: "/jeweller/rates", label: "Gold rate", icon: "coin" },
];

/** Sidebar shell for the jeweller area. Shows a live count of quotes waiting for a decision. */
export function ConsoleShell({ onSignOut }: { onSignOut: () => void }): ReactNode {
  const [waiting, setWaiting] = useState(0);
  useEffect(() => {
    let live = true;
    const load = () => jewellerApi.queue().then((q) => live && setWaiting((q.pending as unknown[]).length)).catch(() => undefined);
    void load();
    const t = setInterval(load, 15000);
    return () => { live = false; clearInterval(t); };
  }, []);

  return (
    <div className="console">
      <aside className="sidebar" aria-label="Jeweller navigation">
        <Brand sub="Jeweller console" />
        <nav className="nav">
          {LINKS.map((l) => (
            <NavLink key={l.to} to={l.to} end={l.end}>
              <Icon name={l.icon} /> {l.label}
              {l.to === "/jeweller" && waiting > 0 && <span className="badge warn count" aria-label={`${waiting} waiting`}>{waiting}</span>}
            </NavLink>
          ))}
        </nav>
        <div className="who">
          <span className="muted">Signed in as <strong>{jewellerAuth.name || "jeweller"}</strong></span>
          <button type="button" className="btn sm" onClick={onSignOut}><Icon name="logout" /> Sign out</button>
        </div>
      </aside>
      <div>
        <nav className="mobile-nav" aria-label="Jeweller navigation">
          {LINKS.map((l) => <NavLink key={l.to} to={l.to} end={l.end}>{l.label}</NavLink>)}
          <a href="#signout" onClick={(e) => { e.preventDefault(); onSignOut(); }}>Sign out</a>
        </nav>
        <main className="main"><Outlet /></main>
      </div>
    </div>
  );
}
