import { render, screen, fireEvent, waitFor, cleanup } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Chat from "./Chat";

const view = (id: string, token?: string) => ({
  case_id: id, status: "waiting_customer", language: "en", waiting: "customer", pending_fields: ["size"], finished: false,
  messages: [{ direction: "out", kind: "question", body: "What is your ring size?", ts: "2026-01-01T00:00:00", pdf_url: null }],
  ...(token ? { access_token: token } : {}),
});
const json = (b: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(b), { status }));

let calls: { url: string; method: string }[];
beforeEach(() => {
  calls = [];
  localStorage.setItem("qirat.case", JSON.stringify({ id: "C-2026-0001", token: "stale-token" }));
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method });
    if (url.includes("/reply") || (method === "GET" && url.includes("/cases/C-2026-0001"))) return json({ detail: "Unknown case." }, 404);
    if (url === "/api/cases" && method === "POST") return json(view("C-2026-0009", "fresh-token"));
    return json({ detail: "unexpected" }, 500);
  }));
});
afterEach(() => { cleanup(); localStorage.clear(); vi.unstubAllGlobals(); });

it("starts a fresh request instead of showing 'Unknown case.' when the saved case no longer exists", async () => {
  render(<MemoryRouter><Chat /></MemoryRouter>);
  fireEvent.change(screen.getByLabelText("Your message"), { target: { value: "18K rose gold ring" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(JSON.parse(localStorage.getItem("qirat.case")!).id).toBe("C-2026-0009"));
  expect(screen.queryByText("Unknown case.")).toBeNull();
  expect(screen.getByText(/started a new one/)).toBeTruthy();
  expect(screen.getByText("What is your ring size?")).toBeTruthy();
  expect(calls.some((c) => c.url === "/api/cases" && c.method === "POST")).toBe(true);
});

it("quietly forgets a stale saved case when loading the page", async () => {
  render(<MemoryRouter><Chat /></MemoryRouter>);
  await waitFor(() => expect(localStorage.getItem("qirat.case")).toBeNull());
  expect(screen.queryByText("Unknown case.")).toBeNull();
});
