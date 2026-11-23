import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Approval from "./Approval";

const json = (b: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(b), { status }));

const detail = (id: string, over: Record<string, unknown> = {}) => ({
  quote_id: id, case_id: "C-2026-0001", version: 1, status: "pending_approval", supersedes: null, kind: "range", language: "en", flags: [], ack_required: [],
  needs_close_look: false, spec: { reference_images: [] }, spec_rows: [{ field: "karat", value: "18", confidence: 0.9, source: "text", flagged: false }],
  quote: { kind: "range", gold_rate_id: "gr_000004", gold_rate_aed_per_g: "360.00", weight_low_g: "4.0", weight_high_g: "6.5", total_low: "1575.00", total_high: "2425.50", assumptions: [],
    lines: [{ code: "metal", label: "18K gold", low: "1440.00", high: "2340.00", formula: "4.0-6.5g x 360.00 AED/g", source_ids: ["gr_000004"] }] },
  matches: [], chosen_sku: null, confirmed_weight_g: null, making_override_aed: null, preview: { status: "failed", label: "x", image_url: null, glb_url: null },
  versions: [], approved_by: null, rejected_reason: null, job_ticket_id: null, conversation: [], bundle: null, ...over,
});

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => { fetchMock = vi.fn(); vi.stubGlobal("fetch", fetchMock); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const mount = (start: string) => render(
  <MemoryRouter initialEntries={[start]}>
    <Link to="/jeweller/quotes/Q-B">go to B</Link>
    <Routes><Route path="/jeweller/quotes/:quoteId" element={<Approval />} /></Routes>
  </MemoryRouter>,
);
const isApprove = (url: string, init?: RequestInit) => String(url).endsWith("/approve") && init?.method === "POST";

it("after approving, the page stays on the same quote and shows it as sent", async () => {
  fetchMock.mockImplementation((url: string, init?: RequestInit) => isApprove(url, init)
    ? json(detail("Q-A", { status: "sent", approved_by: "Salim" })) : json(detail("Q-A")));
  mount("/jeweller/quotes/Q-A");
  fireEvent.click(await screen.findByRole("button", { name: /Approve and send/ }));
  expect(await screen.findByText(/Quote sent to the customer/)).toBeTruthy();
  expect(screen.getByText("Quote Q-A")).toBeTruthy();
  await new Promise((r) => setTimeout(r, 50));  // nothing moves it later either
  expect(screen.getByText("Quote Q-A")).toBeTruthy();
  expect(screen.getByText(/Approved by Salim/)).toBeTruthy();
});

it("an answer about a different quote never replaces the page: it shows this quote's real state instead", async () => {
  let approved = false;
  fetchMock.mockImplementation((url: string, init?: RequestInit) => {
    if (isApprove(url, init)) { approved = true; return json(detail("Q-OTHER", { status: "sent" })); }  // the server answered about another quote
    return json(detail("Q-A", approved ? { status: "sent", approved_by: "Salim" } : {}));
  });
  mount("/jeweller/quotes/Q-A");
  fireEvent.click(await screen.findByRole("button", { name: /Approve and send/ }));
  expect(await screen.findByText(/Approved by Salim/)).toBeTruthy();
  expect(screen.getByText("Quote Q-A")).toBeTruthy();
  expect(screen.queryByText("Quote Q-OTHER")).toBeNull();
});

it("a slow load of the quote visited before cannot take over the page", async () => {
  let resolveA: (r: Response) => void = () => undefined;
  fetchMock.mockImplementation((url: string) => String(url).endsWith("/quotes/Q-A")
    ? new Promise<Response>((res) => { resolveA = res; }) : json(detail("Q-B")));
  mount("/jeweller/quotes/Q-A");
  fireEvent.click(screen.getByRole("link", { name: "go to B" }));  // the jeweller moves on before A has loaded
  expect(await screen.findByText("Quote Q-B")).toBeTruthy();
  await act(async () => { resolveA(await json(detail("Q-A"))); await new Promise((r) => setTimeout(r, 20)); });  // A arrives late
  expect(screen.getByText("Quote Q-B")).toBeTruthy();
  expect(screen.queryByText("Quote Q-A")).toBeNull();
});

it("approving one quote of a bundle from its own page keeps that page (the stock quote, not the custom one)", async () => {
  const opt = (option: string, id: string, extra = {}) => ({ option, quote_id: id, status: "pending_approval", kind: "range", version: 1, total_low: "1.00", total_high: "2.00",
    flags: [] as string[], ack_required: [] as string[], ...extra });
  const bundle = (status: string) => ({ id: "B-1", status, this: "stock", decided_by: null, decided_at: null,
    options: [opt("custom", "Q-1"), opt("stock", "Q-2", { sku: "SKU-1005", name_en: "Rose gold halo ring", image_url: null })] });
  let decidedBody: Record<string, unknown> = {};
  fetchMock.mockImplementation((url: string, init?: RequestInit) => {
    if (String(url).endsWith("/decide")) { decidedBody = JSON.parse(String(init?.body)); return json(detail("Q-2", { status: "sent", bundle: bundle("decided") })); }
    return json(detail("Q-2", { bundle: bundle("pending") }));
  });
  render(<MemoryRouter initialEntries={["/jeweller/quotes/Q-2"]}><Routes><Route path="/jeweller/quotes/:quoteId" element={<Approval />} /></Routes></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: /Approve both and send/ }));
  await waitFor(() => expect(decidedBody.approve).toEqual(["custom", "stock"]));
  expect(decidedBody.quote_id).toBe("Q-2");  // tells the server which quote the page is showing
  expect(await screen.findByText(/Decided/)).toBeTruthy();
  expect(screen.getByText("Quote Q-2")).toBeTruthy();
});

it("an edit still moves the page to the new version it creates (that one is on purpose)", async () => {
  fetchMock.mockImplementation((url: string, init?: RequestInit) => String(url).endsWith("/edit") && init?.method === "POST"
    ? json(detail("Q-A2", { version: 2, supersedes: "Q-A" })) : json(detail("Q-A", { matches: [{ sku: "SKU-1", name_en: "Ring", match_score: 0.7, reliable: false, total: "100.00", price_error: null, image_url: null }] })));
  mount("/jeweller/quotes/Q-A");
  fireEvent.click(await screen.findByRole("button", { name: /Closest stock pieces/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Use this piece" }));
  expect(await screen.findByText("Quote Q-A2")).toBeTruthy();
});
