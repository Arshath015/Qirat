import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, aed, Json, jewellerApi } from "../api";
import Icon from "../components/Icon";
import { useToast } from "../components/Toast";

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const spec = (p: Json) => `${p.karat}K ${p.colour} gold · ${Number(p.weight_g).toFixed(2)} g`;
const stoneLine = (p: Json) => (p.stones as Json[]).length
  ? (p.stones as Json[]).map((s) => `${s.count} × ${s.label}${s.carat_each ? ` ${Number(s.carat_each)} ct` : ""}`).join(", ")
  : "No stones";

type Form = { name_en: string; name_ar: string; piece_type: string; karat: string; colour: string; weight_g: string; qty: string; making_rule_id: string; stones: { stone_rate_id: string; count: string; carat_each: string }[] };
const EMPTY: Form = { name_en: "", name_ar: "", piece_type: "ring", karat: "18", colour: "yellow", weight_g: "", qty: "1", making_rule_id: "", stones: [] };

function toForm(p: Json): Form {
  return { name_en: p.name_en ?? "", name_ar: p.name_ar ?? "", piece_type: p.piece_type, karat: String(p.karat), colour: p.colour, weight_g: String(p.weight_g),
    qty: String(p.qty), making_rule_id: p.making_rule_id ?? "",
    stones: (p.stones as Json[]).map((s) => ({ stone_rate_id: s.stone_rate_id, count: String(s.count), carat_each: s.carat_each ? String(Number(s.carat_each)) : "" })) };
}

/** Stock catalogue: the pieces the assistant offers customers. Add, edit, remove, change units, replace the photo. */
export default function Stock() {
  const [data, setData] = useState<Json | null>(null);
  const [opts, setOpts] = useState<Json | null>(null);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const [type, setType] = useState("all");
  const [editing, setEditing] = useState<{ piece: Json | null } | null>(null);
  const [removing, setRemoving] = useState<Json | null>(null);
  const toast = useToast();

  const load = useCallback(async () => {
    try { setData(await jewellerApi.stock()); setError(""); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not load the stock."); }
  }, []);
  useEffect(() => { void load(); jewellerApi.stockOptions().then(setOpts).catch(() => undefined); }, [load]);

  const items = (data?.items ?? []) as Json[];
  const totals = (data?.totals ?? {}) as Json;
  const types = useMemo(() => ["all", ...Array.from(new Set(items.map((i) => i.piece_type as string)))], [items]);
  const shown = items.filter((i) =>
    (type === "all" || i.piece_type === type) &&
    (!q.trim() || `${i.sku} ${i.name_en} ${i.name_ar ?? ""} ${i.piece_type}`.toLowerCase().includes(q.trim().toLowerCase())));

  async function setQty(p: Json, qty: number) {
    if (qty < 0) return;
    try { await jewellerApi.editPiece(p.sku, { qty }); await load(); }
    catch (e) { toast(e instanceof ApiError ? e.message : "Could not change the units.", "bad"); }
  }
  async function remove(p: Json) {
    try { await jewellerApi.removePiece(p.sku); toast(`${p.sku} removed from the catalogue`); setRemoving(null); await load(); }
    catch (e) { toast(e instanceof ApiError ? e.message : "Could not remove the piece.", "bad"); }
  }

  return (
    <div>
      <div className="page-head">
        <div><h1>Stock catalogue</h1><p>The pieces your assistant offers customers. Prices follow today's gold rate.</p></div>
        <button type="button" className="btn primary" onClick={() => setEditing({ piece: null })}><Icon name="plus" /> Add piece</button>
      </div>
      {error && <p role="alert" className="error" style={{ marginBottom: 12 }}>{error}</p>}

      <div className="kpis">
        <div className="kpi"><div className="label">Pieces</div><div className="value">{totals.pieces ?? 0}</div><div className="note">In the catalogue</div></div>
        <div className="kpi"><div className="label">Units in stock</div><div className="value">{totals.units ?? 0}</div><div className="note">Across all pieces</div></div>
        <div className="kpi"><div className="label">Sold out</div><div className="value">{totals.sold_out ?? 0}</div><div className="note">Not offered to customers</div></div>
        <div className="kpi"><div className="label">Stock value</div><div className="value">{aed(totals.value_aed ?? "0")}</div><div className="note">AED at today's rate</div></div>
      </div>

      <div className="toolbar">
        <label className="search"><Icon name="search" /><input type="search" placeholder="Search by name or SKU" aria-label="Search stock" value={q} onChange={(e) => setQ(e.target.value)} /></label>
        <div className="tabs" role="group" aria-label="Filter by piece type">
          {types.map((t) => <button key={t} type="button" aria-pressed={type === t} className={type === t ? "on" : ""} onClick={() => setType(t)}>{t === "all" ? "All" : cap(t)}</button>)}
        </div>
      </div>

      {data && shown.length === 0 && <div className="card"><div className="body empty"><p>{items.length === 0 ? "No pieces yet. Add your first one." : "Nothing matches your search."}</p></div></div>}
      <div className="catalog">
        {shown.map((p) => (
          <article key={p.sku} className={`piece${p.qty <= 0 ? " soldout" : ""}`}>
            <div className="piece-photo">
              {p.image_url ? <img src={p.image_url} alt={p.name_en} loading="lazy" /> : <div className="piece-noimg"><Icon name="image" /><span>No photo</span></div>}
              <code className="piece-sku">{p.sku}</code>
              {p.qty <= 0 && <span className="badge bad piece-flag">Sold out</span>}
            </div>
            <div className="piece-body">
              <h3>{p.name_en}</h3>
              {p.name_ar && <div className="piece-ar" dir="rtl" lang="ar">{p.name_ar}</div>}
              <div className="piece-spec">{cap(p.piece_type)} · {spec(p)}</div>
              <div className="piece-stones">{stoneLine(p)}</div>
              <div className="piece-foot">
                <div className="piece-price">{p.price_aed ? <><small>AED</small> {aed(p.price_aed)}</> : <span className="muted small">Add a {p.karat}K rate to price</span>}</div>
                <div className="stepper" role="group" aria-label={`Units of ${p.sku}`}>
                  <button type="button" aria-label={`One less ${p.sku}`} disabled={p.qty <= 0} onClick={() => void setQty(p, p.qty - 1)}><Icon name="minus" /></button>
                  <span aria-live="polite"><strong>{p.qty}</strong> unit{p.qty === 1 ? "" : "s"}</span>
                  <button type="button" aria-label={`One more ${p.sku}`} onClick={() => void setQty(p, p.qty + 1)}><Icon name="plus" /></button>
                </div>
              </div>
              <div className="piece-actions">
                <button type="button" className="btn sm" onClick={() => setEditing({ piece: p })}><Icon name="edit" /> Edit</button>
                <button type="button" className="btn sm danger" onClick={() => setRemoving(p)}><Icon name="trash" /> Remove</button>
              </div>
            </div>
          </article>
        ))}
      </div>

      {editing && opts && (
        <PieceDrawer piece={editing.piece} opts={opts} onClose={() => setEditing(null)}
          onSaved={async (msg) => { setEditing(null); toast(msg); await load(); }} />
      )}
      {removing && (
        <div className="modal-back" role="presentation" onClick={() => setRemoving(null)}>
          <div className="modal card" role="dialog" aria-modal="true" aria-label={`Remove ${removing.sku}`} onClick={(e) => e.stopPropagation()}>
            <div className="body">
              <h2>Remove {removing.sku}?</h2>
              <p className="muted" style={{ marginTop: 8 }}>{removing.name_en} will no longer be offered to customers. Quotes that already mention it stay as they are.</p>
              <div className="row" style={{ marginTop: 18, justifyContent: "flex-end" }}>
                <button type="button" className="btn" onClick={() => setRemoving(null)}>Keep it</button>
                <button type="button" className="btn danger" onClick={() => void remove(removing)}><Icon name="trash" /> Remove piece</button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function PieceDrawer({ piece, opts, onClose, onSaved }: { piece: Json | null; opts: Json; onClose: () => void; onSaved: (msg: string) => Promise<void> }) {
  const [f, setF] = useState<Form>(piece ? toForm(piece) : EMPTY);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(piece?.image_url ?? null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const set = (patch: Partial<Form>) => setF((cur) => ({ ...cur, ...patch }));
  const stoneOpt = (id: string) => (opts.stones as Json[]).find((s) => s.id === id);
  const rules = (opts.making_rules as Json[]);

  useEffect(() => () => { if (preview?.startsWith("blob:")) URL.revokeObjectURL(preview); }, [preview]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);

  function pick(e: React.ChangeEvent<HTMLInputElement>) {
    const next = e.target.files?.[0];
    if (!next) return;
    setFile(next);
    setPreview(URL.createObjectURL(next));
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setErr("");
    const body = {
      name_en: f.name_en.trim(), name_ar: f.name_ar.trim() || null, piece_type: f.piece_type, karat: Number(f.karat), colour: f.colour,
      weight_g: f.weight_g, qty: Number(f.qty || 0), making_rule_id: f.making_rule_id || undefined,
      stones: f.stones.map((s) => ({ stone_rate_id: s.stone_rate_id, count: Number(s.count || 1), carat_each: s.carat_each ? s.carat_each : null })),
    };
    setBusy(true);
    try {
      const saved = piece ? await jewellerApi.editPiece(piece.sku, body) : await jewellerApi.addPiece(body);
      if (file) {
        try { await jewellerApi.pieceImage(saved.sku, file); }
        catch (ie) { setErr(`${saved.sku} was saved, but the photo failed: ${ie instanceof ApiError ? ie.message : "upload error"}`); setBusy(false); return; }
      }
      await onSaved(piece ? `${saved.sku} updated` : `${saved.sku} added to the catalogue`);
    } catch (ex) { setErr(ex instanceof ApiError ? ex.message : "Could not save the piece."); setBusy(false); }
  }

  return (
    <div className="drawer-back" role="presentation" onClick={onClose}>
      <form className="drawer" role="dialog" aria-modal="true" aria-label={piece ? `Edit ${piece.sku}` : "Add a piece"} onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <header>
          <div><div className="drawer-kicker">{piece ? piece.sku : "New piece"}</div><h2>{piece ? "Edit piece" : "Add a piece"}</h2></div>
          <button type="button" className="btn icon-only ghost" aria-label="Close" onClick={onClose}><Icon name="x" /></button>
        </header>
        <div className="drawer-body">
          <div className="photo-pick">
            <div className="photo-pick-img">{preview ? <img src={preview} alt="Piece preview" /> : <div className="piece-noimg"><Icon name="image" /><span>No photo</span></div>}</div>
            <div>
              <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" className="visually-hidden" aria-label="Piece photo" onChange={pick} />
              <button type="button" className="btn sm" onClick={() => fileRef.current?.click()}><Icon name="upload" /> {preview ? "Replace photo" : "Upload photo"}</button>
              <p className="muted small" style={{ marginTop: 6 }}>JPEG, PNG or WebP, up to 8 MB. A clean photo on a plain background works best.</p>
            </div>
          </div>

          <label className="field">Name (English)<input required minLength={2} value={f.name_en} onChange={(e) => set({ name_en: e.target.value })} placeholder="e.g. Rose gold solitaire ring" /></label>
          <label className="field">Name (Arabic, optional)<input dir="rtl" lang="ar" value={f.name_ar} onChange={(e) => set({ name_ar: e.target.value })} /></label>
          <div className="field-grid">
            <label className="field">Piece
              <select value={f.piece_type} onChange={(e) => set({ piece_type: e.target.value })}>{(opts.piece_types as string[]).map((t) => <option key={t} value={t}>{cap(t)}</option>)}</select></label>
            <label className="field">Karat
              <select value={f.karat} onChange={(e) => set({ karat: e.target.value })}>{(opts.karats as number[]).map((k) => <option key={k} value={k}>{k}K</option>)}</select></label>
            <label className="field">Gold colour
              <select value={f.colour} onChange={(e) => set({ colour: e.target.value })}>{(opts.colours as string[]).map((c) => <option key={c} value={c}>{cap(c)}</option>)}</select></label>
            <label className="field">Weight (g)
              <input required inputMode="decimal" value={f.weight_g} onChange={(e) => set({ weight_g: e.target.value })} placeholder="4.500" /></label>
            <label className="field">Units in stock
              <input required inputMode="numeric" value={f.qty} onChange={(e) => set({ qty: e.target.value.replace(/\D/g, "") })} /></label>
            <label className="field">Making charge
              <select value={f.making_rule_id} onChange={(e) => set({ making_rule_id: e.target.value })}>
                <option value="">Standard for this piece</option>
                {rules.map((r) => <option key={r.id} value={r.id}>{r.piece_type ? cap(r.piece_type) : "Default"} rule</option>)}
              </select></label>
          </div>

          <fieldset className="stones">
            <legend>Stones</legend>
            {f.stones.length === 0 && <p className="muted small">No stones. Add one if the piece is set with diamonds, rubies and so on.</p>}
            {f.stones.map((s, i) => {
              const o = stoneOpt(s.stone_rate_id);
              const perCarat = !o || o.unit === "per_carat";
              const upd = (patch: Partial<Form["stones"][number]>) => set({ stones: f.stones.map((x, j) => (j === i ? { ...x, ...patch } : x)) });
              return (
                <div className="stone-row" key={i}>
                  <select aria-label={`Stone ${i + 1}`} value={s.stone_rate_id} onChange={(e) => upd({ stone_rate_id: e.target.value })}>
                    {(opts.stones as Json[]).map((x) => <option key={x.id} value={x.id}>{cap(x.label)}</option>)}
                  </select>
                  <input aria-label={`Stone ${i + 1} count`} inputMode="numeric" value={s.count} onChange={(e) => upd({ count: e.target.value.replace(/\D/g, "") })} />
                  <span className="muted small">×</span>
                  {perCarat ? <input aria-label={`Stone ${i + 1} carat each`} inputMode="decimal" placeholder="carat each" value={s.carat_each} onChange={(e) => upd({ carat_each: e.target.value })} /> : <span className="muted small stone-nocarat">priced per piece</span>}
                  <button type="button" className="btn icon-only ghost sm" aria-label={`Remove stone ${i + 1}`} onClick={() => set({ stones: f.stones.filter((_, j) => j !== i) })}><Icon name="trash" /></button>
                </div>
              );
            })}
            <button type="button" className="btn sm" onClick={() => set({ stones: [...f.stones, { stone_rate_id: (opts.stones as Json[])[0]?.id ?? "", count: "1", carat_each: "" }] })}><Icon name="plus" /> Add a stone</button>
          </fieldset>
          <p className="muted small">The price is worked out from the weight, karat, stones and making charge at today's gold rate, VAT included.</p>
          {err && <p role="alert" className="error">{err}</p>}
        </div>
        <footer>
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn primary" disabled={busy}>{busy ? "Saving…" : piece ? "Save changes" : "Add to catalogue"}</button>
        </footer>
      </form>
    </div>
  );
}
