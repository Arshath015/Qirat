import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ToastProvider } from "../components/Toast";
import Stock from "./Stock";

const json = (b: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(b), { status }));
const piece = (sku: string, extra = {}) => ({
  sku, name_en: `Piece ${sku}`, name_ar: null, piece_type: "ring", karat: 18, colour: "rose", weight_g: "5.250",
  stones: [{ stone_rate_id: "pb_st_dia", type: "diamond", label: "diamond", count: 1, carat_each: "0.50" }], qty: 2, making_rule_id: "pb_mk_ring",
  making_label: "ring", price_aed: "3482.85", image_url: `/api/catalog/${sku}.jpg?v=1`, updated_at: null, updated_by: null, ...extra,
});
const list = (items: unknown[]) => ({ items, totals: { pieces: items.length, units: 5, sold_out: 1, value_aed: "10448.55" } });
const OPTIONS = {
  piece_types: ["ring", "pendant"], karats: [24, 22, 18], colours: ["yellow", "white", "rose"],
  stones: [{ id: "pb_st_dia", type: "diamond", quality: null, label: "diamond", unit: "per_carat" }, { id: "pb_st_pearl", type: "pearl", quality: null, label: "pearl", unit: "per_piece" }],
  making_rules: [{ id: "pb_mk_ring", piece_type: "ring" }, { id: "pb_mk_default", piece_type: null }],
};

let items: ReturnType<typeof piece>[];
let calls: { method: string; url: string; body?: string }[];
beforeEach(() => {
  items = [piece("SKU-1001"), piece("SKU-4001", { piece_type: "earrings", name_en: "Studs", qty: 0 }), piece("SKU-5001", { piece_type: "pendant", name_en: "Teardrop pendant", price_aed: null })];
  calls = [];
  vi.stubGlobal("fetch", vi.fn((url: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    calls.push({ method, url, body: typeof init.body === "string" ? init.body : undefined });
    if (url.endsWith("/stock/options")) return json(OPTIONS);
    if (url.endsWith("/stock") && method === "GET") return json(list(items));
    if (url.endsWith("/stock") && method === "POST") return json(piece("SKU-1023", { name_en: "New ring" }), 201);
    if (method === "PUT") return json(piece("SKU-1001", { qty: 3 }));
    if (method === "DELETE") return json({ removed: "SKU-1001" });
    return json({}, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const mount = () => render(<MemoryRouter><ToastProvider><Stock /></ToastProvider></MemoryRouter>);

it("shows every piece as a card with SKU, name, spec, stones, price and units, and the totals above", async () => {
  mount();
  expect(await screen.findByText("Piece SKU-1001")).toBeTruthy();
  const card = screen.getByText("Piece SKU-1001").closest("article") as HTMLElement;
  expect(within(card).getByText("SKU-1001")).toBeTruthy();
  expect(within(card).getByText(/18K rose gold · 5.25 g/)).toBeTruthy();
  expect(within(card).getByText("1 × diamond 0.5 ct")).toBeTruthy();
  expect(within(card).getByText("3,482.85")).toBeTruthy();
  expect(within(card).getByText("2")).toBeTruthy();
  expect(within(card).getByRole("img").getAttribute("src")).toBe("/api/catalog/SKU-1001.jpg?v=1");
  expect(screen.getByText("Sold out", { selector: ".badge" })).toBeTruthy();  // SKU-4001 has no units
  expect(screen.getByText("10,448.55")).toBeTruthy();
  expect(screen.getByText(/Add a 18K rate to price/)).toBeTruthy();  // a piece the engine cannot price says why
});

it("searches by name or SKU and filters by piece type", async () => {
  mount();
  await screen.findByText("Piece SKU-1001");
  fireEvent.change(screen.getByLabelText("Search stock"), { target: { value: "teardrop" } });
  expect(screen.queryByText("Piece SKU-1001")).toBeNull();
  expect(screen.getByText("Teardrop pendant")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Search stock"), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "Earrings" }));
  expect(screen.getByText("Studs")).toBeTruthy();
  expect(screen.queryByText("Teardrop pendant")).toBeNull();
});

it("the plus button adds a unit through the API", async () => {
  mount();
  await screen.findByText("Piece SKU-1001");
  fireEvent.click(screen.getByRole("button", { name: "One more SKU-1001" }));
  await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url.endsWith("/stock/SKU-1001") && c.body === JSON.stringify({ qty: 3 }))).toBe(true));
});

it("adds a piece from the form: sends the spec, with stones, and reloads the list", async () => {
  mount();
  await screen.findByText("Piece SKU-1001");
  fireEvent.click(screen.getByRole("button", { name: /Add piece/ }));
  const form = await screen.findByRole("dialog", { name: "Add a piece" });
  fireEvent.change(within(form).getByLabelText(/Name \(English\)/), { target: { value: "New ring" } });
  fireEvent.change(within(form).getByLabelText(/Weight/), { target: { value: "4.5" } });
  fireEvent.click(within(form).getByRole("button", { name: /Add a stone/ }));
  fireEvent.change(within(form).getByLabelText("Stone 1 carat each"), { target: { value: "0.3" } });
  fireEvent.click(within(form).getByRole("button", { name: "Add to catalogue" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const post = calls.find((c) => c.method === "POST")!;
  expect(JSON.parse(post.body!)).toMatchObject({ name_en: "New ring", piece_type: "ring", karat: 18, colour: "yellow", weight_g: "4.5", qty: 1,
    stones: [{ stone_rate_id: "pb_st_dia", count: 1, carat_each: "0.3" }] });
  expect(await screen.findByText("SKU-1023 added to the catalogue")).toBeTruthy();
  expect(calls.filter((c) => c.method === "GET" && c.url.endsWith("/stock")).length).toBe(2);
});

it("a per-piece stone (a pearl) asks for no carat", async () => {
  mount();
  await screen.findByText("Piece SKU-1001");
  fireEvent.click(screen.getByRole("button", { name: /Add piece/ }));
  const form = await screen.findByRole("dialog");
  fireEvent.click(within(form).getByRole("button", { name: /Add a stone/ }));
  fireEvent.change(within(form).getByLabelText("Stone 1"), { target: { value: "pb_st_pearl" } });
  expect(within(form).queryByLabelText("Stone 1 carat each")).toBeNull();
  expect(within(form).getByText("priced per piece")).toBeTruthy();
});

it("edit opens the form filled in, and a server refusal stays visible in the form", async () => {
  mount();
  await screen.findByText("Piece SKU-1001");
  fireEvent.click(within(screen.getByText("Piece SKU-1001").closest("article") as HTMLElement).getByRole("button", { name: /Edit/ }));
  const form = await screen.findByRole("dialog", { name: "Edit SKU-1001" });
  expect((within(form).getByLabelText(/Name \(English\)/) as HTMLInputElement).value).toBe("Piece SKU-1001");
  expect((within(form).getByLabelText(/Weight/) as HTMLInputElement).value).toBe("5.250");
  (fetch as unknown as ReturnType<typeof vi.fn>).mockImplementationOnce(() => json({ detail: "No gold rate for 22K yet: add it under Gold rate first." }, 422));
  fireEvent.click(within(form).getByRole("button", { name: "Save changes" }));
  expect((await within(form).findByRole("alert")).textContent).toMatch(/No gold rate/);
});

it("remove asks first, then calls DELETE; keeping it changes nothing", async () => {
  mount();
  await screen.findByText("Piece SKU-1001");
  fireEvent.click(within(screen.getByText("Piece SKU-1001").closest("article") as HTMLElement).getByRole("button", { name: /Remove/ }));
  const dlg = screen.getByRole("dialog", { name: "Remove SKU-1001" });
  fireEvent.click(within(dlg).getByRole("button", { name: "Keep it" }));
  expect(calls.some((c) => c.method === "DELETE")).toBe(false);
  fireEvent.click(within(screen.getByText("Piece SKU-1001").closest("article") as HTMLElement).getByRole("button", { name: /Remove/ }));
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Remove piece/ }));
  await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url.endsWith("/stock/SKU-1001"))).toBe(true));
  expect(await screen.findByText("SKU-1001 removed from the catalogue")).toBeTruthy();
});
