import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import History from "./History";

const json = (b: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(b), { status }));
const item = (id: string, status: string, extra = {}) => ({
  quote_id: id, case_id: "C-2026-0001", version: 1, kind: "range", status, total_low: "1575.00", total_high: "2425.50", summary: "18K rose gold ring",
  date: "2026-11-15T10:30:00", created_at: "2026-11-15T09:00:00", decided_by: "Salim", rejected_reason: null, supersedes: null, ...extra,
});
const all = {
  counts: { approved: 0, sent: 1, accepted: 1, rejected: 1, superseded: 0 },
  items: [item("Q-2026-0003", "rejected", { rejected_reason: "too low" }), item("Q-2026-0002", "accepted"), item("Q-2026-0001", "sent")],
};

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  fetchMock = vi.fn((url: string) => json(url.includes("status=sent") ? { ...all, items: [all.items[2]] } : all));
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const mount = () => render(<MemoryRouter initialEntries={["/jeweller/history"]}><Routes><Route path="/jeweller/history" element={<History />} /></Routes></MemoryRouter>);

it("lists past quotes with their date, status, who decided and a link to each", async () => {
  mount();
  expect(await screen.findByText("Q-2026-0003")).toBeTruthy();
  const rows = screen.getAllByRole("row").slice(1);
  expect(rows.length).toBe(3);
  expect(within(rows[0]).getByText("Rejected")).toBeTruthy();
  expect(within(rows[0]).getByText("too low")).toBeTruthy();
  expect(within(rows[1]).getByText("Accepted")).toBeTruthy();
  expect(within(rows[2]).getByText("Sent")).toBeTruthy();
  expect(within(rows[0]).getAllByText("Salim").length).toBe(1);
  expect(within(rows[0]).getAllByText(/2026/).length).toBeGreaterThan(0);  // the date (and the quote id)
  expect(screen.getByRole("link", { name: "Q-2026-0001" }).getAttribute("href")).toBe("/jeweller/quotes/Q-2026-0001");
});

it("filters by status through the API and shows a count on each filter", async () => {
  mount();
  await screen.findByText("Q-2026-0003");
  fireEvent.click(screen.getByRole("button", { name: /^Sent/ }));
  await waitFor(() => expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith("/api/jeweller/history?status=sent"))).toBe(true));
  await waitFor(() => expect(screen.queryByText("Q-2026-0003")).toBeNull());
  expect(screen.getByText("Q-2026-0001")).toBeTruthy();
  expect(screen.getByRole("button", { name: /^All/ }).textContent).toContain("3");
});

it("says so when there is nothing yet and shows an error if the history cannot load", async () => {
  fetchMock.mockImplementation(() => json({ counts: {}, items: [] }));
  mount();
  expect(await screen.findByText(/No quotes here yet/)).toBeTruthy();
  cleanup();
  fetchMock.mockImplementation(() => json({ detail: "boom" }, 500));
  mount();
  expect((await screen.findByRole("alert")).textContent).toContain("boom");
});
