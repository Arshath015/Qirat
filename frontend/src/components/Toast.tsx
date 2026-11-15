import { createContext, ReactNode, useCallback, useContext, useRef, useState } from "react";
import Icon from "./Icon";

type Tone = "ok" | "bad";
type Toast = { id: number; tone: Tone; text: string };
const Ctx = createContext<(text: string, tone?: Tone) => void>(() => undefined);

export const useToast = () => useContext(Ctx);

/** Brief confirmations for actions (approved, rate saved). Errors that need action stay inline as alerts. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const next = useRef(1);
  const push = useCallback((text: string, tone: Tone = "ok") => {
    const id = next.current++;
    setItems((cur) => [...cur, { id, tone, text }]);
    setTimeout(() => setItems((cur) => cur.filter((t) => t.id !== id)), 4500);
  }, []);
  return (
    <Ctx.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map((t) => (
          <div key={t.id} className={`toast ${t.tone}`}><Icon name={t.tone === "ok" ? "check" : "alert"} /> <span>{t.text}</span></div>
        ))}
      </div>
    </Ctx.Provider>
  );
}
