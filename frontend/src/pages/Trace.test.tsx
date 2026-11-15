import { render, screen, cleanup } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Trace from "./Trace";

const steps = [
  { step: 1, tool: "extract_spec", decided_by: "policy", reason: "intake", input: { text: "18K ring" }, output: { method: "rules_only" }, confidence: 0.9, latency_ms: 1.5, error: null, summary: "method rules_only; flags: missing:size" },
  { step: 2, tool: "price_quote", decided_by: "llm", reason: "chosen", input: {}, output: {}, confidence: 0.9, latency_ms: 4, error: null, summary: "Q-2026-0001 exact AED 6130.69" },
  { step: 3, tool: "send_quote", decided_by: "fallback", reason: "illegal move", input: {}, output: null, confidence: null, latency_ms: 0.2, error: "ApprovalError: nope", summary: "failed: ApprovalError: nope" },
];

beforeEach(() => vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify({ case_id: "C-2026-0001", steps }))))));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("lists each tool call with who chose it, confidence, a summary, and totals", async () => {
  render(
    <MemoryRouter initialEntries={["/jeweller/cases/C-2026-0001/trace"]}>
      <Routes><Route path="/jeweller/cases/:caseId/trace" element={<Trace />} /></Routes>
    </MemoryRouter>,
  );
  expect(await screen.findByText("extract_spec")).toBeTruthy();
  expect(screen.getByText("price_quote")).toBeTruthy();
  expect(screen.getAllByText(/confidence 90%/).length).toBe(2);
  expect(screen.getByText(/Q-2026-0001 exact AED 6130.69/)).toBeTruthy();
  expect(screen.getByTestId("totals").textContent).toBe("3 steps · 6 ms in tools · 1 chosen by the LLM · 1 fell back to the default · 1 errors");
  expect(screen.getByText("ApprovalError: nope", { selector: "p.error" })).toBeTruthy();
});
