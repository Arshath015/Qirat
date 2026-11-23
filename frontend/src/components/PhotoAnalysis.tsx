import { useState } from "react";
import { Json } from "../api";

const GROUPS: { id: string; label: string; kinds: string[] }[] = [
  { id: "piece", label: "Piece", kinds: ["piece"] },
  { id: "metal", label: "Metal colour", kinds: ["metal"] },
  { id: "centre", label: "Centre stone", kinds: ["centre_stone"] },
  { id: "stones", label: "Small stones", kinds: ["stone", "stone_cluster"] },
];
const FIELD_WORD: Record<string, string> = { piece_type: "piece type", colour: "colour", centre_stone: "centre stone", side_stones: "side stones" };

/** The customer's reference photo with what the analysis found drawn on it: the piece, each metal tone, the likely centre
 *  stone and every small stone. Each group can be switched off; hovering a legend row highlights its boxes. */
export default function PhotoAnalysis({ url, annotations }: { url: string; annotations: Json[] }) {
  const [off, setOff] = useState<string[]>([]);
  const [hot, setHot] = useState<string | null>(null);
  const present = GROUPS.filter((g) => annotations.some((a) => g.kinds.includes(a.kind as string)));
  const shown = annotations.filter((a) => {
    const g = GROUPS.find((x) => x.kinds.includes(a.kind as string));
    return g && !off.includes(g.id);
  });
  return (
    <figure className="analysis">
      <div className="analysis-frame">
        <img src={url} alt="Customer reference photo with the analysis drawn on it" />
        <div className="analysis-layer" aria-hidden="true">
          {shown.map((a, i) => (
            <span key={i} className={`abox ab-${a.kind as string}${a.kind === hot ? " hot" : ""}${a.tone ? ` tone-${a.tone as string}` : ""}`}
              style={{ left: `${(a.x as number) * 100}%`, top: `${(a.y as number) * 100}%`, width: `${(a.w as number) * 100}%`, height: `${(a.h as number) * 100}%` }}
              title={a.label as string} />
          ))}
        </div>
      </div>
      <ul className="analysis-legend" aria-label="What the analysis found">
        {present.map((g) => {
          const items = annotations.filter((a) => g.kinds.includes(a.kind as string));
          const first = items[0];
          const count = g.id === "stones" ? items.filter((a) => a.kind === "stone").length : items.length;
          const label = g.id === "stones" && count === 0 ? (items[0].label as string) : g.id === "stones" ? `${count} small stone${count === 1 ? "" : "s"}` : (first.label as string);
          return (
            <li key={g.id} onMouseEnter={() => setHot(g.kinds[0])} onMouseLeave={() => setHot(null)}>
              <label>
                <input type="checkbox" checked={!off.includes(g.id)} onChange={(e) => setOff(e.target.checked ? off.filter((x) => x !== g.id) : [...off, g.id])} />
                <span className={`swatch ab-${g.kinds[0]}`} aria-hidden="true" />
                <span><strong>{g.label}</strong> <span className="muted">{label}</span></span>
              </label>
              <span className="muted small">{FIELD_WORD[first.field as string] ?? ""}</span>
            </li>
          );
        })}
      </ul>
      <figcaption>Customer's reference photo (visible to you only). Boxes show what the image analysis looked at; it reads colour and stone count only.</figcaption>
    </figure>
  );
}
