import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import App from "../App";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("the first page has separate doors for sizing, customer chat, and the jeweller dashboard", () => {
  render(<MemoryRouter initialEntries={["/"]}><App /></MemoryRouter>);
  const size = screen.getByRole("link", { name: /Open ring and bangle size guide/ });
  const chat = screen.getByRole("link", { name: /Open the customer chat on WhatsApp/ });
  const crm = screen.getByRole("link", { name: /Open the jeweller dashboard/ });
  expect(size.getAttribute("href")).toBe("/size");
  expect(chat.getAttribute("href")).toBe("/chat");
  expect(crm.getAttribute("href")).toBe("/jeweller");
  expect(screen.getByRole("heading", { name: "Find your size" })).toBeTruthy();
  expect(screen.getByText(/Measure with a ruler, paper, or thread/)).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Chat on WhatsApp" })).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Jeweller dashboard" })).toBeTruthy();
  expect(screen.getAllByRole("link").length).toBe(3);
});

it("the chat lives at /chat and looks like WhatsApp: business header, encryption notice, message box, send button", () => {
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response("{}"))));
  localStorage.clear();
  render(<MemoryRouter initialEntries={["/chat"]}><App /></MemoryRouter>);
  expect(screen.getByText("Qirat Jewellers")).toBeTruthy();
  expect(screen.getByText("online")).toBeTruthy();
  expect(screen.getByText(/end-to-end encrypted/)).toBeTruthy();
  expect(screen.getByLabelText("Your message").getAttribute("placeholder")).toBe("Message");
  expect(screen.getByRole("button", { name: "Send" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Back to home" }).getAttribute("href")).toBe("/");
});

it("an unknown address goes back to the first page", () => {
  render(<MemoryRouter initialEntries={["/nowhere"]}><App /></MemoryRouter>);
  expect(screen.getByRole("heading", { name: "Chat on WhatsApp" })).toBeTruthy();
});
