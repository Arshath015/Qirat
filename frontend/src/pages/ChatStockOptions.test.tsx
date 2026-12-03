import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Chat from "./Chat";

const json = (b: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(b), { status }));
const options = [
  { sku: "SKU-1001", name: "Rose gold solitaire ring", price: "7164.94", currency: "AED", image_url: "/api/catalog/SKU-1001.jpg" },
  { sku: "SKU-1005", name: "Rose gold halo ring", price: "3482.85", currency: "AED", image_url: "/api/catalog/SKU-1005.jpg" },
  { sku: "SKU-9999", name: "Piece without a photo", price: "1200.00", currency: "AED", image_url: null },
];
const base = { case_id: "C-2026-0001", status: "waiting_customer", language: "en", finished: false, quote_status: null };
const picking = {
  ...base, waiting: "customer", pending_fields: ["stock_pick"],
  quick_replies: [{ field: "stock_pick", label: "Rose gold halo ring", value: "Rose gold halo ring" }, { field: "stock_pick", label: "None of these", value: "None of these, a custom quote" }],
  messages: [{ direction: "out", kind: "stock_options", body: "Here are the closest pieces we have in stock, each at its exact price. Which one would you like?", ts: "2026-01-01T10:00:00", pdf_url: null, quote: null, options }],
};

let calls: { url: string; method: string; body?: FormData }[];
beforeEach(() => {
  calls = [];
  localStorage.setItem("qirat.case", JSON.stringify({ id: "C-2026-0001", token: "tok" }));
});
afterEach(() => { cleanup(); localStorage.clear(); vi.unstubAllGlobals(); });

function stub(view: unknown, after?: unknown) {
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    calls.push({ url, method: init?.method ?? "GET", body: init?.body as FormData | undefined });
    return json(init?.method === "POST" && after ? after : view);
  }));
}
const mount = () => render(<MemoryRouter><Chat /></MemoryRouter>);

it("shows each stock piece with its real photo, name and exact price", async () => {
  stub(picking);
  mount();
  const list = await screen.findByRole("list", { name: "Stock pieces" });
  const cards = within(list).getAllByRole("listitem");
  expect(cards.length).toBe(3);
  expect((within(cards[0]).getByRole("img") as HTMLImageElement).getAttribute("src")).toBe("/api/catalog/SKU-1001.jpg");
  expect(within(cards[0]).getByText("Rose gold solitaire ring")).toBeTruthy();
  expect(within(cards[0]).getByText("7,164.94")).toBeTruthy();
  expect(within(cards[1]).getByText("3,482.85")).toBeTruthy();
  expect(within(cards[0]).getByText(/Exact price, VAT included/)).toBeTruthy();
  expect(within(cards[2]).queryByRole("img")).toBeNull();  // no photo: a blank slot, not a broken image
});

it("marks the stock piece currently in use", async () => {
  const view = {
    ...picking,
    waiting: "jeweller",
    pending_fields: [],
    quick_replies: [],
    messages: [{ ...picking.messages[0], options: options.map((option, index) => ({ ...option, in_use: index === 1 })) }],
  };
  stub(view);
  mount();
  const list = await screen.findByRole("list", { name: "Stock pieces" });
  const cards = within(list).getAllByRole("listitem");
  expect(within(cards[1]).getByText("In use")).toBeTruthy();
  expect(within(cards[0]).queryByText("In use")).toBeNull();
});

it("choosing a piece sends its name as the answer", async () => {
  stub(picking, { ...picking, pending_fields: [], waiting: "jeweller", quick_replies: [] });
  mount();
  const list = await screen.findByRole("list", { name: "Stock pieces" });
  fireEvent.click(within(within(list).getAllByRole("listitem")[1]).getByRole("button", { name: "Choose this piece" }));
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/reply"))).toBe(true));
  expect(calls.find((c) => c.method === "POST")!.body!.get("text")).toBe("Rose gold halo ring");
});

it("the pieces cannot be chosen once the question has been answered", async () => {
  stub({ ...picking, pending_fields: [], waiting: "jeweller", quick_replies: [] });
  mount();
  const list = await screen.findByRole("list", { name: "Stock pieces" });
  for (const b of within(list).getAllByRole("button", { name: "Choose this piece" })) expect((b as HTMLButtonElement).disabled).toBe(true);
});

it("shows the stock options in Arabic copy", async () => {
  stub({ ...picking, language: "ar", messages: [{ ...picking.messages[0], body: "أي قطعة تفضل؟" }] });
  mount();
  const list = await screen.findByRole("list", { name: "Stock pieces" });
  expect(within(list).getAllByRole("button", { name: "اختر هذه القطعة" }).length).toBe(3);
  expect(within(list).getAllByText(/السعر النهائي شاملاً الضريبة/).length).toBe(3);
});

const quoteMsg = (ref: string, option: string, status: string, extra = {}) => ({
  direction: "out", kind: "quote", body: `Your quote ${ref}.`, ts: "2026-01-01T10:05:00", pdf_url: `/api/media/quotes/${ref}.pdf`,
  quote: { ref, kind: option === "stock" ? "exact" : "range", currency: "AED", total_low: option === "stock" ? "3482.85" : "1701.00",
    total_high: option === "stock" ? "3482.85" : "2695.88", karat: 18, status, version: 1, option, ...extra },
});

it("when two options were sent each card says what it is and is accepted on its own", async () => {
  const sent = { ...base, status: "waiting_customer", waiting: "customer", pending_fields: [], quote_status: "sent", quick_replies: [],
    messages: [quoteMsg("Q-2026-0001", "custom", "sent"), quoteMsg("Q-2026-0002", "stock", "sent", { piece: "Rose gold halo ring" })] };
  stub(sent, { ...sent, quote_status: "accepted", messages: [quoteMsg("Q-2026-0001", "custom", "superseded"), quoteMsg("Q-2026-0002", "stock", "accepted", { piece: "Rose gold halo ring" })] });
  mount();
  expect(await screen.findByText("Made to your exact spec")).toBeTruthy();
  expect(screen.getByText("From our stock: Rose gold halo ring")).toBeTruthy();
  const buttons = screen.getAllByRole("button", { name: /Accept this quote/ });
  expect(buttons.length).toBe(2);  // not only the last one
  fireEvent.click(buttons[1]);
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.includes("/accept"))).toBe(true));
  expect(calls.find((c) => c.method === "POST")!.url).toContain("?quote_id=Q-2026-0002");  // says WHICH option
  expect(await screen.findByText("Quote accepted")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Accept this quote/ })).toBeNull();
  // the option that was not chosen says so, instead of just losing its button
  const custom = (await screen.findByText("Made to your exact spec")).closest(".quote-card") as HTMLElement;
  expect(within(custom).getByText("No longer available")).toBeTruthy();
  expect(custom.className).toContain("unavailable");
  const stock = screen.getByText("From our stock: Rose gold halo ring").closest(".quote-card") as HTMLElement;
  expect(within(stock).queryByText("No longer available")).toBeNull();
  expect(within(stock).getByText("Quote accepted")).toBeTruthy();
});

it("shows the unavailable label in Arabic, and not on an ordinary quote card", async () => {
  const view = { ...base, language: "ar", waiting: "customer", pending_fields: [], quote_status: "accepted", quick_replies: [],
    messages: [quoteMsg("Q-2026-0001", "custom", "superseded"), quoteMsg("Q-2026-0002", "stock", "accepted", { piece: "Rose gold halo ring" })] };
  stub(view);
  mount();
  expect(await screen.findByText("لم يعد متاحاً")).toBeTruthy();
  cleanup();
  stub({ ...base, waiting: "customer", pending_fields: [], quote_status: "sent", quick_replies: [], messages: [quoteMsg("Q-2026-0003", "", "sent", { option: undefined })] });
  mount();
  await screen.findByText(/Estimated total/);
  expect(screen.queryByText("No longer available")).toBeNull();
});

it("says the price is to be confirmed when today's rate is missing, never showing a figure", async () => {
  stub({ ...picking, messages: [{ ...picking.messages[0], options: [{ ...options[0], price: null }] }] });
  mount();
  const list = await screen.findByRole("list", { name: "Stock pieces" });
  const card = within(list).getAllByRole("listitem")[0];
  expect(within(card).getByText("Price to be confirmed by the jeweller")).toBeTruthy();
  expect(within(card).queryByText(/n\/a|Exact price/)).toBeNull();
  expect((within(card).getByRole("button", { name: "Choose this piece" }) as HTMLButtonElement).disabled).toBe(false);
});

it("does not repeat every card as a reply button, so the cards are not buried", async () => {
  stub(picking);
  mount();
  await screen.findByRole("list", { name: "Stock pieces" });
  const chips = within(screen.getByRole("group", { name: "Quick replies" })).getAllByRole("button").map((b) => b.textContent);
  expect(chips).toEqual(["None of these"]);
});
