import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Approval from "./Approval";
import Queue from "./Queue";

const json = (b: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(b), { status }));

const opt = (option: string, quote_id: string, extra = {}) => ({
  option, quote_id, status: "pending_approval", kind: option === "stock" ? "exact" : "range", version: 1,
  total_low: option === "stock" ? "3482.85" : "1701.00", total_high: option === "stock" ? "3482.85" : "2695.88", flags: [`bundle:${option}`] as string[], ack_required: [] as string[], ...extra,
});
const bundle = (over = {}) => ({
  id: "B-2026-0001", status: "pending", this: "custom", decided_by: null, decided_at: null,
  options: [opt("custom", "Q-2026-0001"), opt("stock", "Q-2026-0002", { sku: "SKU-1005", name_en: "Rose gold halo ring", name_ar: null, image_url: "/api/catalog/SKU-1005.jpg" })], ...over,
});
const detail = (b: unknown) => ({
  quote_id: "Q-2026-0001", case_id: "C-2026-0001", version: 1, status: "pending_approval", supersedes: null, kind: "range", language: "en", flags: ["bundle:custom"],
  needs_close_look: false, spec: { reference_images: [] }, spec_rows: [{ field: "karat", value: "18", confidence: 0.9, source: "text", flagged: false }],
  quote: { kind: "range", gold_rate_id: "gr_000004", gold_rate_aed_per_g: "360.00", weight_low_g: "4.0", weight_high_g: "6.5", total_low: "1701.00", total_high: "2695.88", assumptions: [],
    lines: [{ code: "metal", label: "18K gold", low: "1440.00", high: "2340.00", formula: "4.0-6.5g x 360.00 AED/g", source_ids: ["gr_000004"] }] },
  matches: [{ sku: "SKU-1005", name_en: "Rose gold halo ring", match_score: 0.7, reliable: false, total: "3482.85", price_error: null, image_url: "/api/catalog/SKU-1005.jpg" }],
  chosen_sku: null, confirmed_weight_g: null, making_override_aed: null, preview: { status: "failed", label: "x", image_url: null, glb_url: null },
  versions: [], approved_by: null, rejected_reason: null, job_ticket_id: null, conversation: [], bundle: b,
});

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => { fetchMock = vi.fn(); vi.stubGlobal("fetch", fetchMock); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const mount = () => render(<MemoryRouter initialEntries={["/jeweller/quotes/Q-2026-0001"]}><Routes><Route path="/jeweller/quotes/:quoteId" element={<Approval />} /></Routes></MemoryRouter>);
const bodyOf = (path: string) => JSON.parse((fetchMock.mock.calls.find((c) => String(c[0]).endsWith(path))![1] as RequestInit).body as string);
const decided = (url: string, init?: RequestInit) => String(url).endsWith("/decide") && init?.method === "POST";

it("shows the custom estimate and the stock piece side by side, with the stock photo and both prices", async () => {
  fetchMock.mockImplementation(() => json(detail(bundle())));
  mount();
  const panel = await screen.findByRole("region", { name: "Custom and stock options" });
  const custom = panel.querySelector('[data-option="custom"]') as HTMLElement;
  const stock = panel.querySelector('[data-option="stock"]') as HTMLElement;
  expect(within(custom).getByText("Custom estimate")).toBeTruthy();
  expect(within(custom).getByText(/1,701\.00/)).toBeTruthy();
  expect(within(stock).getByText("Stock piece: Rose gold halo ring")).toBeTruthy();
  expect((within(stock).getByRole("img") as HTMLImageElement).getAttribute("src")).toBe("/api/catalog/SKU-1005.jpg");
  expect(within(stock).getByText("3,482.85")).toBeTruthy();
  expect(within(stock).getByRole("link", { name: /View this quote/ }).getAttribute("href")).toBe("/jeweller/quotes/Q-2026-0002");
});

it("a bundled quote has no single approve/reject bar, no edit panel and no Use this piece button", async () => {
  fetchMock.mockImplementation(() => json(detail(bundle())));
  mount();
  await screen.findByRole("region", { name: "Custom and stock options" });
  expect(screen.queryByRole("region", { name: "Decision" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Use this piece" })).toBeNull();
  expect(screen.queryByText(/Edit and re-price/)).toBeNull();
});

it("approves both options in one step", async () => {
  fetchMock.mockImplementation((url: string, init?: RequestInit) => decided(url, init)
    ? json(detail(bundle({ status: "decided", decided_by: "Salim" }))) : json(detail(bundle())));
  mount();
  fireEvent.click(await screen.findByRole("button", { name: /Approve both and send/ }));
  await waitFor(() => expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith("/api/jeweller/bundles/B-2026-0001/decide"))).toBe(true));
  expect(bodyOf("/decide")).toEqual({ approve: ["custom", "stock"], acknowledged: [], quote_id: "Q-2026-0001" });
  expect(await screen.findByText(/Decided by Salim/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Approve both/ })).toBeNull();
});

it("approves just one option when the other is unticked", async () => {
  fetchMock.mockImplementation((url: string, init?: RequestInit) => decided(url, init) ? json(detail(bundle({ status: "decided" }))) : json(detail(bundle())));
  mount();
  await screen.findByRole("region", { name: "Custom and stock options" });
  fireEvent.click(within(document.querySelector('[data-option="stock"]') as HTMLElement).getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: /Approve the custom option and send/ }));
  await waitFor(() => expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith("/decide"))).toBe(true));
  expect(bodyOf("/decide").approve).toEqual(["custom"]);
});

it("cannot approve with nothing ticked, and Offer neither sends an empty approval with the reason", async () => {
  fetchMock.mockImplementation((url: string, init?: RequestInit) => decided(url, init) ? json(detail(bundle({ status: "decided" }))) : json(detail(bundle())));
  mount();
  await screen.findByRole("region", { name: "Custom and stock options" });
  for (const box of screen.getAllByRole("checkbox", { name: /Approve this option/ })) fireEvent.click(box);
  expect((screen.getByRole("button", { name: /Choose an option to approve/ }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Reason for not offering"), { target: { value: "not viable" } });
  fireEvent.click(screen.getByRole("button", { name: /Offer neither/ }));
  await waitFor(() => expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith("/decide"))).toBe(true));
  expect(bodyOf("/decide")).toEqual({ approve: [], acknowledged: [], reject_reason: "not viable", quote_id: "Q-2026-0001" });
});

it("asks for each unconfirmed price-driving flag of the options being approved before the button works", async () => {
  const b = bundle();
  b.options[1] = { ...b.options[1], flags: ["bundle:stock", "unconfirmed:karat"], ack_required: ["unconfirmed:karat"] };
  fetchMock.mockImplementation((url: string, init?: RequestInit) => decided(url, init) ? json(detail(bundle({ status: "decided" }))) : json(detail(b)));
  mount();
  const approve = await screen.findByRole("button", { name: /Approve both and send/ }) as HTMLButtonElement;
  expect(approve.disabled).toBe(true);
  fireEvent.click(screen.getByRole("checkbox", { name: /the karat is unconfirmed/ }));
  expect(approve.disabled).toBe(false);
  fireEvent.click(approve);
  await waitFor(() => expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith("/decide"))).toBe(true));
  expect(bodyOf("/decide")).toEqual({ approve: ["custom", "stock"], acknowledged: ["unconfirmed:karat"], quote_id: "Q-2026-0001" });
});

it("shows the decided bundle's two statuses and no decision buttons", async () => {
  const b = bundle({ status: "decided", decided_by: "Salim" });
  b.options[0] = { ...b.options[0], status: "sent" };
  b.options[1] = { ...b.options[1], status: "rejected" };
  fetchMock.mockImplementation(() => json({ ...detail(b), status: "sent" }));
  mount();
  const panel = await screen.findByRole("region", { name: "Custom and stock options" });
  expect(within(panel).getByText("Sent to the customer")).toBeTruthy();
  expect(within(panel).getByText("Not offered")).toBeTruthy();
  expect(within(panel).queryByRole("button")).toBeNull();
});

it("the queue lists a bundle once, marked custom + stock, with both prices", async () => {
  fetchMock.mockImplementation(() => json({
    reminders: [], needs_attention: [],
    pending: [{ quote_id: "Q-2026-0001", case_id: "C-2026-0001", version: 1, kind: "range", total_low: "1701.00", total_high: "2695.88", flags: [], created_at: "2026-11-15T10:00:00",
      summary: "18K rose gold ring", request: "18K rose gold ring size 12", has_photo: false,
      bundle: { id: "B-2026-0001", stock_quote_id: "Q-2026-0002", stock_sku: "SKU-1005", stock_name: "Rose gold halo ring", stock_total: "3482.85" } }],
  }));
  render(<MemoryRouter><Queue /></MemoryRouter>);
  expect(await screen.findByText("Custom + stock")).toBeTruthy();
  expect(screen.getByText(/or 3,482\.85 for Rose gold halo ring/)).toBeTruthy();
  expect(screen.queryByText("Q-2026-0002")).toBeNull();
});
