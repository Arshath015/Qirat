import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import Chat from "./Chat";
import Queue from "./Queue";

const json = (b: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(b), { status }));

afterEach(() => { cleanup(); localStorage.clear(); vi.unstubAllGlobals(); });

it("U2: a start-new-request control is visible in the middle of a conversation and clears the saved case", async () => {
  localStorage.setItem("qirat.case", JSON.stringify({ id: "C-2026-0001", token: "t" }));
  vi.stubGlobal("fetch", vi.fn(() => json({
    case_id: "C-2026-0001", status: "waiting_customer", language: "en", waiting: "customer", pending_fields: ["size"], finished: false,
    messages: [{ direction: "out", kind: "question", body: "What is your ring size?", ts: "2026-01-01T00:00:00", pdf_url: null }],
  })));
  render(<MemoryRouter><Chat /></MemoryRouter>);
  await screen.findByText("What is your ring size?");
  fireEvent.click(screen.getByRole("button", { name: /start a new request/i }));
  await waitFor(() => expect(localStorage.getItem("qirat.case")).toBeNull());
  expect(screen.queryByText("What is your ring size?")).toBeNull();
});

it("U3: a Needs attention case shows a plain-language reason, the request and the spec, not only a code and a trace link", async () => {
  vi.stubGlobal("fetch", vi.fn(() => json({
    pending: [], reminders: [],
    needs_attention: [{
      case_id: "C-2026-0004", status: "Needs attention", escalation: "customer_did_not_answer:colour", price_failure: null,
      reason: "The customer was asked about the gold colour and did not give a usable answer.",
      next_step: "Contact the customer, or fill the detail in yourself.", request: "18K ring with 3 diamonds", summary: "18K gold ring", since: new Date(Date.now() - 5 * 60000).toISOString().replace("Z", ""), started: "2026-01-01T00:00:00",
      spec_rows: [{ field: "karat", value: "18", confidence: 0.9, source: "text", flagged: false }],
    }],
  })));
  render(<MemoryRouter><Queue /></MemoryRouter>);
  const row = await screen.findByTestId("attention-case");
  expect(screen.getByText(/did not give a usable answer/)).toBeTruthy();
  expect(screen.getByText(/Contact the customer/)).toBeTruthy();
  expect(screen.getByText(/18K ring with 3 diamonds/)).toBeTruthy();
  expect(screen.getByText("18K gold ring")).toBeTruthy();  // what the case is, at a glance
  expect(screen.getByText(/ago$/)).toBeTruthy();  // and when it stopped
  fireEvent.click(row);  // the spec opens under the row
  expect(screen.getByText("karat")).toBeTruthy();
  expect(screen.queryByText("customer_did_not_answer:colour")).toBeNull();
});
