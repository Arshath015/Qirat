import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";

vi.mock("./api", async (orig) => {
  const mod = await orig<typeof import("./api")>();
  return { ...mod, jewellerAuth: { token: "t", name: "Salim", set: () => {}, clear: () => {} } };
});

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ pending: [], needs_attention: [], recent: [] }), { status: 200, headers: { "Content-Type": "application/json" } })));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("jeweller deep links", () => {
  for (const path of ["/jeweller/approvals", "/jeweller/no-such-page", "/jeweller"]) {
    it(`${path} shows the approvals queue, never a blank page`, async () => {
      render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
      await waitFor(() => expect(screen.getAllByText(/approvals/i).length).toBeGreaterThan(0));
      expect(document.querySelector("main")?.textContent?.trim().length ?? 0).toBeGreaterThan(0);
    });
  }
});
