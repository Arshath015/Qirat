import { ReactNode } from "react";
import Icon from "./Icon";

/** One numbered, collapsible step of the approval page. The content stays mounted when collapsed (it is only hidden), so what a
 *  section holds is never lost or reloaded by opening and closing it. */
export default function ApprovalSection({ id, n, title, hint, badge, open, onToggle, children }: {
  id: string; n: number; title: string; hint?: string; badge?: ReactNode; open: boolean; onToggle: () => void; children: ReactNode;
}) {
  return (
    <section className={`asec${open ? " open" : ""}`} id={`sec-${id}`} aria-label={title}>
      <button type="button" className="asec-head" aria-expanded={open} aria-controls={`sec-${id}-body`} onClick={onToggle}>
        <span className="asec-num" aria-hidden="true">{n}</span>
        <span className="asec-title"><strong>{title}</strong>{hint && <small>{hint}</small>}</span>
        {badge && <span className="asec-badge">{badge}</span>}
        <Icon name="chevron" className="asec-chev" />
      </button>
      <div className="asec-body" id={`sec-${id}-body`} hidden={!open}>{children}</div>
    </section>
  );
}
