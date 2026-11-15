import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Chat from "./Chat";

const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status });
const reply = (messages: unknown[]) => ({
  case_id: "C-2026-0001", access_token: "tok", status: "waiting_customer", language: "en", waiting: "customer", pending_fields: ["size"],
  finished: false, quick_replies: [], messages,
});

let resolvePost: (r: Response) => void;
beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    if (url === "/api/cases" && init?.method === "POST") return new Promise<Response>((res) => { resolvePost = res; });  // the agent is "thinking"
    return Promise.resolve(json({ detail: "unexpected" }, 500));
  }));
});
afterEach(() => { cleanup(); localStorage.clear(); vi.unstubAllGlobals(); });

function typeAndSend(text: string) {
  fireEvent.change(screen.getByLabelText("Your message"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
}

it("shows the sent message in the thread and clears the box at once, before the reply arrives", async () => {
  render(<MemoryRouter><Chat /></MemoryRouter>);
  typeAndSend("An 18K rose gold ring");
  // the server has not answered yet
  expect(await screen.findByText("An 18K rose gold ring")).toBeTruthy();
  expect((screen.getByLabelText("Your message") as HTMLTextAreaElement).value).toBe("");
  expect(screen.getByLabelText("Typing")).toBeTruthy();  // and the agent is shown as typing

  resolvePost(json(reply([
    { direction: "in", kind: "message", body: "An 18K rose gold ring", ts: "2026-01-01T00:00:00" },
    { direction: "out", kind: "question", body: "What is your ring size?", ts: "2026-01-01T00:00:01" },
  ])));
  expect(await screen.findByText("What is your ring size?")).toBeTruthy();
  await waitFor(() => expect(screen.queryByLabelText("Typing")).toBeNull());
  expect(screen.getAllByText("An 18K rose gold ring").length).toBe(1);  // the server's copy replaced it: no duplicate
});

it("puts the text back and says so if the message could not be sent", async () => {
  render(<MemoryRouter><Chat /></MemoryRouter>);
  typeAndSend("An 18K rose gold ring");
  expect(await screen.findByText("An 18K rose gold ring")).toBeTruthy();
  resolvePost(json({ detail: "The shop is busy." }, 503));
  await waitFor(() => expect((screen.getByLabelText("Your message") as HTMLTextAreaElement).value).toBe("An 18K rose gold ring"));
  expect(screen.getByRole("alert").textContent).toContain("busy");
  expect(screen.queryByText("An 18K rose gold ring", { selector: ".bubble" })).toBeNull();  // the unsent bubble is gone
});
