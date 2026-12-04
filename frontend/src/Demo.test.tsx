import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import App from "./App";
import { jewellerAuth } from "./api";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); localStorage.clear(); });

it("demo mode: /jeweller opens the dashboard straight away, with no sign-in page and no sign-out button", async () => {
  localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify({ pending: [], needs_attention: [], reminders: [], rates: [] })))));
  render(<MemoryRouter initialEntries={["/jeweller"]}><App /></MemoryRouter>);
  expect(await screen.findByText(/Welcome back, Jeweller/)).toBeTruthy();
  expect(screen.queryByText("Access token")).toBeNull();
  expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  expect(jewellerAuth.token).toBe("dev-token");  // the API calls carry the demo token
});
