import { FormEvent, ReactNode, useEffect, useState } from "react";
import { Link, NavLink, Outlet } from "react-router-dom";
import { DEFAULT_JEWELLER, DEMO_MODE, jewellerApi, jewellerAuth } from "../api";
import Icon from "./Icon";
import Logo from "./Logo";

export function Brand({ sub = "Custom orders" }: { sub?: string }) {  // the logo alone; `sub` names the area for screen readers
  return (
    <Link to="/" className="brand" aria-label={`Qirat ${sub}, home`}>
      <span className="mark" aria-hidden="true"><Logo /></span>
    </Link>
  );
}

export function SignIn({ onDone }: { onDone: () => void }) {
  const [token, setToken] = useState("");
  const [name, setName] = useState(jewellerAuth.name);
  function submit(e: FormEvent) {
    e.preventDefault();
    jewellerAuth.set(token.trim(), name.trim() || DEFAULT_JEWELLER);
    onDone();
  }
  return (
    <div className="auth">
      <form className="card auth-card" onSubmit={submit}>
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
        <Link to="/" className="muted small" style={{ textAlign: "center" }}>Back to home</Link>
      </form>
    </div>
  );
}

const LINKS: { to: string; label: string; icon: "clipboard" | "coin" | "clock" | "grid" | "cube" | "gem"; end?: boolean }[] = [
  { to: "/jeweller", label: "Approvals", icon: "clipboard", end: true },
  { to: "/jeweller/orders", label: "Orders", icon: "gem" },
  { to: "/jeweller/history", label: "History", icon: "clock" },
  { to: "/jeweller/stock", label: "Stock", icon: "cube" },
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

  const name = jewellerAuth.name;
  const initials = name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase() || "J";
  const today = new Date().toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });

  return (
    <div className="console">
      <aside className="sidebar" aria-label="Jeweller navigation">
        <Brand sub="Jeweller dashboard" />
        <div className="nav-label">Workspace</div>
        <nav className="nav">
          {LINKS.map((l) => (
            <NavLink key={l.to} to={l.to} end={l.end}>
              <Icon name={l.icon} /> {l.label}
              {l.to === "/jeweller" && waiting > 0 && <span className="badge warn count" aria-label={`${waiting} waiting`}>{waiting}</span>}
            </NavLink>
          ))}
        </nav>
        <Link to="/chat" className="side-promo">
          <Icon name="chat" />
          <span><strong>Customer chat</strong><small>See what the customer sees</small></span>
        </Link>
        <div className="who">
          <span className="avatar-md" aria-hidden="true">{initials}</span>
          <span className="who-text"><strong>{name}</strong><small>Jeweller</small></span>
          {!DEMO_MODE && <button type="button" className="btn sm ghost-light" onClick={onSignOut} aria-label="Sign out"><Icon name="logout" /> Sign out</button>}
        </div>
      </aside>
      <div className="console-main">
        <header className="topbar">
          <div><div className="topbar-hello">Welcome back, {name}</div><div className="topbar-date">{today}</div></div>
          <Link to="/" className="btn sm outline-royal"><Icon name="arrow" /> Home</Link>
        </header>
        <nav className="mobile-nav" aria-label="Jeweller navigation">
          {LINKS.map((l) => <NavLink key={l.to} to={l.to} end={l.end}>{l.label}</NavLink>)}
          {!DEMO_MODE && <a href="#signout" onClick={(e) => { e.preventDefault(); onSignOut(); }}>Sign out</a>}
        </nav>
        <main className="main"><Outlet /></main>
      </div>
    </div>
  );
}
