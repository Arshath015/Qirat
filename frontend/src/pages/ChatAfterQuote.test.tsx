import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Chat from "./Chat";

const quote = (ref: string, status: string) => ({
  direction: "out", kind: "quote", body: `Your quote ${ref}`, ts: "2026-01-01T10:00:00", pdf_url: null, options: null,
  quote: { ref, kind: "range", currency: "AED", total_low: "100.00", total_high: "120.00", karat: 22, status, version: 1 },
});
// the quote has been sent: the case rests as finished, but the customer has not decided
const sent = {
  case_id: "C-2026-0001", status: "done", language: "en", finished: true, outcome: "completed", quote_status: "sent", waiting: null,
  pending_fields: [], quick_replies: [], can_reply: true, acceptable_quotes: ["Q-1"], messages: [quote("Q-1", "sent")],
};

let calls: { url: string; method: string; body?: FormData }[];
beforeEach(() => {
  calls = [];
  localStorage.setItem("qirat.case", JSON.stringify({ id: "C-2026-0001", token: "tok" }));
});
afterEach(() => { cleanup(); localStorage.clear(); vi.unstubAllGlobals(); });

function stub(view: unknown) {
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    calls.push({ url, method: init?.method ?? "GET", body: init?.body as FormData | undefined });
    return Promise.resolve(new Response(JSON.stringify(view), { status: 200 }));
  }));
}
const mount = () => render(<MemoryRouter><Chat /></MemoryRouter>);

it("keeps the message box open after a quote, next to the Accept button", async () => {
  stub(sent);
  mount();
  const box = await screen.findByLabelText("Your message");
  expect(screen.getByRole("button", { name: /Accept this quote/ })).toBeTruthy();
  fireEvent.change(box, { target: { value: "can you make the stone smaller" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/reply"))).toBe(true));
  expect(calls.find((c) => c.method === "POST")!.body!.get("text")).toBe("can you make the stone smaller");
});

it("lets the earlier quote be accepted while a revised one is with the jeweller", async () => {
  stub({ ...sent, finished: false, quote_status: "pending_approval", waiting: "jeweller" });
  mount();
  fireEvent.click(await screen.findByRole("button", { name: /Accept this quote/ }));
  await waitFor(() => expect(calls.some((c) => c.url.includes("/accept"))).toBe(true));
  expect(calls.find((c) => c.url.includes("/accept"))!.url).toContain("Q-1");
});

it("marks a replaced quote as no longer available", async () => {
  stub({ ...sent, acceptable_quotes: ["Q-2"], messages: [quote("Q-1", "superseded"), quote("Q-2", "sent")] });
  mount();
  expect(await screen.findByText("No longer available")).toBeTruthy();
  expect(screen.getAllByRole("button", { name: /Accept this quote/ }).length).toBe(1);
});

it("closes the box once the order is decided", async () => {
  stub({ ...sent, can_reply: false, acceptable_quotes: [], quote_status: "accepted", messages: [quote("Q-1", "accepted")] });
  mount();
  expect(await screen.findByRole("button", { name: "Start a new request" })).toBeTruthy();
  expect(screen.queryByLabelText("Your message")).toBeNull();
});
