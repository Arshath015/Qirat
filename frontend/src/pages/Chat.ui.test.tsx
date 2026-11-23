import { render, screen, fireEvent, waitFor, cleanup } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Chat from "./Chat";

const json = (b: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(b), { status }));
const base = { case_id: "C-2026-0003", status: "waiting_customer", language: "en", finished: false, outcome: null };

let posted: FormData[];
function stub(view: Record<string, unknown>) {
  posted = [];
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    if (init?.method === "POST" && url.endsWith("/reply")) { posted.push(init.body as FormData); return json(view); }
    return json(view);
  }));
}
beforeEach(() => localStorage.setItem("qirat.case", JSON.stringify({ id: "C-2026-0003", token: "t" })));
afterEach(() => { cleanup(); localStorage.clear(); vi.unstubAllGlobals(); });
const mount = () => render(<MemoryRouter><Chat /></MemoryRouter>);

it("shows tap-to-answer chips for the current question and sends the chosen one", async () => {
  stub({ ...base, waiting: "customer", pending_fields: ["karat"], quote_status: null,
    quick_replies: [{ field: "karat", label: "18K", value: "18K" }, { field: "karat", label: "22K", value: "22K" }],
    messages: [{ direction: "out", kind: "question", body: "Which gold karat would you like?", ts: "2026-01-01T10:00:00", pdf_url: null, quote: null }] });
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "18K" }));
  await waitFor(() => expect(posted.length).toBe(1));
  expect(posted[0].get("text")).toBe("18K");
});

it("shows a sent quote as a card with the total, a PDF link and an accept button, then accepts it", async () => {
  const sent = { ...base, status: "done", waiting: null, finished: true, quote_status: "sent", pending_fields: [], quick_replies: [],
    messages: [{ direction: "out", kind: "quote", body: "Your quote Q-2026-0001: 18K gold ring.", ts: "2026-01-01T10:05:00", pdf_url: "/api/media/quotes/x.pdf",
      quote: { ref: "Q-2026-0001", kind: "exact", currency: "AED", total_low: "7164.94", total_high: "7164.94", karat: 18, status: "sent", version: 1 } }] };
  const accepted = { ...sent, quote_status: "accepted" };
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${url}`);
    return json(url.endsWith("/accept") ? accepted : sent);
  }));
  mount();
  expect(await screen.findByText("7,164.94")).toBeTruthy();
  expect(screen.getByText(/Total incl. VAT/)).toBeTruthy();
  expect(screen.getByRole("link", { name: /Download PDF/ }).getAttribute("href")).toBe("/api/media/quotes/x.pdf");
  fireEvent.click(screen.getByRole("button", { name: /Accept this quote/ }));
  await waitFor(() => expect(calls.some((c) => c.startsWith("POST") && c.endsWith("/accept"))).toBe(true));
  expect(await screen.findByText("Quote accepted")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Accept this quote/ })).toBeNull();
});

it("renders Arabic conversations right-to-left with Arabic interface text", async () => {
  stub({ ...base, language: "ar", waiting: "customer", pending_fields: ["size"], quote_status: null, quick_replies: [],
    messages: [{ direction: "out", kind: "question", body: "ما مقاس الخاتم؟", ts: "2026-01-01T10:00:00", pdf_url: null, quote: null }] });
  const { container } = mount();
  expect(await screen.findByText("ما مقاس الخاتم؟")).toBeTruthy();
  expect(container.querySelector(".wa-stage")!.getAttribute("dir")).toBe("ltr");  // the WhatsApp frame does not mirror
  expect(container.querySelector(".bubble")!.getAttribute("dir")).toBe("auto");  // the message text picks its own direction
  expect(screen.getByLabelText("Your message").getAttribute("placeholder")).toBe("اكتب رسالة");
});

it("starts with a welcome screen and example requests that fill the message box", () => {
  localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(() => json({})));
  mount();
  fireEvent.click(screen.getByRole("button", { name: /smaller centre stone/ }));
  expect((screen.getByLabelText("Your message") as HTMLTextAreaElement).value).toMatch(/smaller centre stone/);
  expect(screen.getByRole("button", { name: "Send" }).hasAttribute("disabled")).toBe(false);
});

it("blocks sending a photo until the customer consents to storing it", async () => {
  localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(() => json({})));
  mount();
  const png = new File([new Uint8Array(1024)], "ring.png", { type: "image/png" });
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:x", revokeObjectURL: () => undefined }));
  fireEvent.change(screen.getByLabelText("Reference photo"), { target: { files: [png] } });
  expect(screen.getByRole("button", { name: "Send" }).hasAttribute("disabled")).toBe(true);
  fireEvent.click(screen.getByRole("checkbox"));
  expect(screen.getByRole("button", { name: "Send" }).hasAttribute("disabled")).toBe(false);
});
