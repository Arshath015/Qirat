import { useState } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { jewellerAuth } from "./api";
import { ConsoleShell, SignIn } from "./components/Console";
import { ToastProvider } from "./components/Toast";
import Approval from "./pages/Approval";
import Chat from "./pages/Chat";
import History from "./pages/History";
import Landing from "./pages/Landing";
import Orders from "./pages/Orders";
import Queue from "./pages/Queue";
import Rates from "./pages/Rates";
import SizePortal from "./pages/SizePortal";
import Stock from "./pages/Stock";
import Trace from "./pages/Trace";

function JewellerArea() {
  const [, bump] = useState(0);
  if (!jewellerAuth.token) return <SignIn onDone={() => bump((n) => n + 1)} />;
  const signOut = () => { jewellerAuth.clear(); bump((n) => n + 1); };
  return (
    <Routes>
      <Route element={<ConsoleShell onSignOut={signOut} />}>
        <Route index element={<Queue />} />
        <Route path="approvals" element={<Queue />} />
        <Route path="quotes/:quoteId" element={<Approval />} />
        <Route path="history" element={<History />} />
        <Route path="orders" element={<Orders />} />
        <Route path="stock" element={<Stock />} />
        <Route path="rates" element={<Rates />} />
        <Route path="cases/:caseId/trace" element={<Trace />} />
        <Route path="*" element={<Navigate to="/jeweller" replace />} />
      </Route>
    </Routes>
  );
}

export default function App() {
  return (
    <ToastProvider>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/chat" element={<Chat />} />
        <Route path="/size" element={<SizePortal />} />
        <Route path="/jeweller/*" element={<JewellerArea />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </ToastProvider>
  );
}
