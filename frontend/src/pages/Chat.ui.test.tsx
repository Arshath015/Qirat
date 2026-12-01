import { render, screen, fireEvent, waitFor, cleanup } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Chat from "./Chat";

vi.mock("../lib/testRecorder", () => ({
  createTestRecording: vi.fn(async (case_id: string, _token: string, view: Record<string, unknown> | null,
    messages: Record<string, unknown>[], issue_note = "") => ({
    version: 1, case_id, recorded_at: "2026-01-01T10:00:00Z",
    conversation: view ?? {}, messages, capture_errors: [], ...(issue_note.trim() ? { issue_note: issue_note.trim() } : {}),
  })),
}));

const json = (b: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(b), { status }));
const base = { case_id: "C-2026-0003", status: "waiting_customer", language: "en", finished: false, outcome: null };

let posted: FormData[];
let savedRecordings: Record<string, unknown>[];
function stub(view: Record<string, unknown>) {
  posted = [];
  savedRecordings = [];
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    if (init?.method === "POST" && url.endsWith("/reply")) { posted.push(init.body as FormData); return json(view); }
    if (init?.method === "POST" && url.endsWith("/test-recordings")) {
      savedRecordings.push(JSON.parse(init.body as string));
      return json({ saved_to: "D:\\Projects\\Qirat\\test-conversations\\20261125-C-2026-0003-test" }, 201);
    }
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
      quote: { ref: "Q-2026-0001", kind: "exact", currency: "AED", total_low: "7164.94", total_high: "7164.94", karat: 18, status: "sent", version: 1,
        preview: { status: "ok", image_url: "/api/media/previews/abc/preview.png", label: "Illustration only: not the final piece" } } }] };
  const accepted = { ...sent, quote_status: "accepted" };
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${url}`);
    return json(url.endsWith("/accept") ? accepted : sent);
  }));
  mount();
  expect(await screen.findByText("7,164.94")).toBeTruthy();
  expect(screen.getByText(/Total incl. VAT/)).toBeTruthy();
  expect(screen.getByAltText(/front, side and top views/).getAttribute("src")).toBe("/api/media/previews/abc/preview.png");
  expect(screen.getByText(/Illustration only: not the final piece · front, side and top views/)).toBeTruthy();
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
  fireEvent.click(screen.getByRole("checkbox", { name: /I agree that the shop stores/ }));
  expect(screen.getByRole("button", { name: "Send" }).hasAttribute("disabled")).toBe(false);
});

it("offers a development-only save button outside the phone and writes the full visible thread", async () => {
  const view = { ...base, waiting: "customer", pending_fields: ["confirm"], quote_status: null, quick_replies: [],
    messages: [
      { direction: "in", kind: "message", body: "I like this", ts: "2026-01-01T10:00:00" },
      { direction: "out", kind: "quote", body: "Quote details", quote: { ref: "Q-1", total_low: "1000" }, ts: "2026-01-01T10:01:00" },
      { direction: "out", kind: "message", options: [{ sku: "stock-1", image_url: "/stock.png" }], ts: "2026-01-01T10:02:00" },
    ] };
  stub(view);
  const { container } = mount();
  expect(await screen.findByText("I like this")).toBeTruthy();
  fireEvent.change(screen.getByRole("textbox", { name: /Issue note/ }), {
    target: { value: "The customer asked for a custom change; do not approve the stock piece unchanged." },
  });
  const saveButton = await screen.findByRole("button", { name: "Save conversation" });
  expect(container.querySelector(".wa-recorder")?.contains(container.querySelector(".wa-phone"))).toBe(false);
  fireEvent.click(saveButton);
  await waitFor(() => expect(savedRecordings).toHaveLength(1));
  const recording = savedRecordings[0];
  expect(recording.messages).toHaveLength(3);
  expect(recording.issue_note).toBe("The customer asked for a custom change; do not approve the stock piece unchanged.");
  expect((recording.messages as Record<string, unknown>[])[1].quote).toEqual({ ref: "Q-1", total_low: "1000" });
  expect((recording.messages as Record<string, unknown>[])[2].options).toEqual([{ sku: "stock-1", image_url: "/stock.png" }]);
  expect(await screen.findByText(/Saved to D:\\Projects\\Qirat\\test-conversations/)).toBeTruthy();
});
