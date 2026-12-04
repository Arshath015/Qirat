// Thin fetch wrapper. The jeweller token is a shared-secret placeholder for real staff auth.
export type Json = Record<string, any>;

const TOKEN_KEY = "qirat.jeweller.token";
const NAME_KEY = "qirat.jeweller.name.v2";
export const DEFAULT_JEWELLER = "Jeweller";

/** Demo mode (the default): the dashboard opens straight away with the demo token, no sign-in page. Build with
 *  VITE_REQUIRE_SIGNIN=true to bring the sign-in page back (the token is then typed in, as for a real deployment). */
export const DEMO_MODE = import.meta.env.VITE_REQUIRE_SIGNIN !== "true";
const DEMO_TOKEN = import.meta.env.VITE_DEMO_TOKEN || "dev-token";

export const jewellerAuth = {
  get token() {
    let stored = "";
    try { stored = localStorage.getItem(TOKEN_KEY) ?? ""; } catch { /* storage blocked */ }
    return stored || (DEMO_MODE ? DEMO_TOKEN : "");
  },
  get name() {
    try { return localStorage.getItem(NAME_KEY) || DEFAULT_JEWELLER; } catch { return DEFAULT_JEWELLER; }
  },
  set(token: string, name: string) {
    try { localStorage.setItem(TOKEN_KEY, token); localStorage.setItem(NAME_KEY, name); } catch { /* storage blocked */ }
  },
  clear() {
    try { localStorage.removeItem(TOKEN_KEY); } catch { /* storage blocked */ }
  },
};

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function request<T = Json>(path: string, init: RequestInit = {}, headers: Record<string, string> = {}): Promise<T> {
  const res = await fetch(path, { ...init, headers: { ...headers, ...(init.headers as Record<string, string> | undefined) } });
  if (!res.ok) {
    let detail = res.statusText;
    try { const body = await res.json(); detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail); } catch { /* not json */ }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

const jw = (): Record<string, string> => ({
  Authorization: `Bearer ${jewellerAuth.token}`,
  "X-Jeweller-Name": jewellerAuth.name,
});

export const customerApi = {
  start(form: FormData) { return request("/api/cases", { method: "POST", body: form }); },
  reply(caseId: string, token: string, form: FormData) {
    return request(`/api/cases/${caseId}/reply`, { method: "POST", body: form }, { "X-Case-Token": token });
  },
  get(caseId: string, token: string) { return request(`/api/cases/${caseId}`, {}, { "X-Case-Token": token }); },
  saveTestRecording(recording: Json) {
    return request("/api/test-recordings", {
      method: "POST", body: JSON.stringify(recording), headers: { "Content-Type": "application/json" },
    });
  },
  sizing(piece: "ring" | "bangle", params: Record<string, number>) {
    return request(`/api/sizing/${piece}?${new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)]))}`);
  },
  accept(caseId: string, token: string, quoteId?: string) {
    return request(`/api/cases/${caseId}/accept${quoteId ? `?quote_id=${encodeURIComponent(quoteId)}` : ""}`, { method: "POST" }, { "X-Case-Token": token });
  },
};

export const jewellerApi = {
  queue() { return request("/api/jeweller/queue", {}, jw()); },
  decideBundle(id: string, body: { approve: string[]; acknowledged: string[]; reject_reason?: string; quote_id?: string }) {
    return request(`/api/jeweller/bundles/${id}/decide`, { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } }, jw());
  },
  history(status?: string) { return request(`/api/jeweller/history${status ? `?status=${status}` : ""}`, {}, jw()); },
  quote(id: string) { return request(`/api/jeweller/quotes/${id}`, {}, jw()); },
  checkPhoto(id: string) { return request(`/api/jeweller/quotes/${id}/photo-check`, { method: "POST" }, jw()); },
  edit(id: string, body: Json) {
    return request(`/api/jeweller/quotes/${id}/edit`, { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } }, jw());
  },
  approve(id: string, acknowledged: string[] = []) {
    return request(`/api/jeweller/quotes/${id}/approve`, { method: "POST", body: JSON.stringify({ acknowledged }), headers: { "Content-Type": "application/json" } }, jw());
  },
  followup(id: string, instruction: string) {
    return request(`/api/jeweller/quotes/${id}/follow-up`, {
      method: "POST", body: JSON.stringify({ instruction }), headers: { "Content-Type": "application/json" },
    }, jw());
  },
  reject(id: string, reason: string) {
    return request(`/api/jeweller/quotes/${id}/reject`, { method: "POST", body: JSON.stringify({ reason }), headers: { "Content-Type": "application/json" } }, jw());
  },
  sendReminder(id: number) { return request(`/api/jeweller/reminders/${id}/send`, { method: "POST" }, jw()); },
  dismissReminder(id: number) { return request(`/api/jeweller/reminders/${id}/dismiss`, { method: "POST" }, jw()); },
  rates() { return request("/api/jeweller/rates", {}, jw()); },
  addRate(karat: number, rate: string, note?: string) {
    return request("/api/jeweller/rates", { method: "POST", body: JSON.stringify({ karat, rate_aed_per_g: rate, note }), headers: { "Content-Type": "application/json" } }, jw());
  },
  /** The customer's photo, fetched with the jeweller token (an <img> tag cannot send it) and returned as an object URL. */
  async photo(path: string): Promise<string> {
    const name = photoFileName(path);
    const res = await fetch(`/api/jeweller/uploads/${encodeURIComponent(name)}`, { headers: jw() });
    if (!res.ok) throw new ApiError(res.status, "Photo not available (it may have been removed after the retention period).");
    return URL.createObjectURL(await res.blob());
  },
  orders() { return request("/api/jeweller/orders", {}, jw()); },
  setOrderStatus(id: string, status: string) {
    return request(`/api/jeweller/orders/${encodeURIComponent(id)}/status`, { method: "PUT", body: JSON.stringify({ status }), headers: { "Content-Type": "application/json" } }, jw());
  },
  stock() { return request("/api/jeweller/stock", {}, jw()); },
  stockOptions() { return request("/api/jeweller/stock/options", {}, jw()); },
  addPiece(body: Json) {
    return request("/api/jeweller/stock", { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } }, jw());
  },
  editPiece(sku: string, body: Json) {
    return request(`/api/jeweller/stock/${encodeURIComponent(sku)}`, { method: "PUT", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } }, jw());
  },
  removePiece(sku: string) { return request(`/api/jeweller/stock/${encodeURIComponent(sku)}`, { method: "DELETE" }, jw()); },
  pieceImage(sku: string, file: File) {
    const form = new FormData();
    form.set("image", file);
    return request(`/api/jeweller/stock/${encodeURIComponent(sku)}/image`, { method: "POST", body: form }, jw());
  },
  trace(caseId: string) { return request(`/api/jeweller/cases/${caseId}/trace`, {}, jw()); },
};

/** The file name of a stored photo path. The server may hand back a Windows path (var\\media\\uploads\\x.jpg): split on both separators. */
export function photoFileName(path: string): string {
  return path.split(/[/\\]/).pop() ?? "";
}

/** Amounts arrive as decimal strings from the API; format for display only, never compute with them. */
export function aed(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "n/a";
  const n = Number(value);
  return Number.isFinite(n) ? n.toLocaleString("en-AE", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : String(value);
}

export function range(low: string, high: string, to = "to"): string {
  return low === high || Number(low) === Number(high) ? aed(low) : `${aed(low)} ${to} ${aed(high)}`;
}
