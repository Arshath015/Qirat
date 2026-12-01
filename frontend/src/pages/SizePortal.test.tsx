import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import SizePortal from "./SizePortal";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("offers ring and bangle sizing and keeps the selected result inside the portal", async () => {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn((url: string) => {
    calls.push(url);
    const data = url.includes("/sizing/ring")
      ? { kind: "ring", us: "7", eu: "54.4", diameter_mm: 17.3, circumference_mm: 54.4 }
      : { kind: "bangle", size_in: "2.4", diameter_mm: 61, size_mm: 61 };
    return Promise.resolve(new Response(JSON.stringify(data), { status: 200 }));
  }));
  render(<MemoryRouter><SizePortal /></MemoryRouter>);

  expect(screen.getByRole("button", { name: /Find my ring size/ })).toBeTruthy();
  expect(screen.getByRole("button", { name: /Find my bangle size/ })).toBeTruthy();
  expect(screen.getByText(/No camera or bank card is needed/)).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: /Find my ring size/ }));
  fireEvent.change(screen.getByLabelText("Inside diameter of my ring (mm)"), { target: { value: "17.3" } });
  expect(await screen.findByText("Ring size US 7 · EU 54.4")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Use this size" }));

  expect(await screen.findByText("My ring size is US 7 (EU 54.4)")).toBeTruthy();
  expect(calls.some((url) => url.includes("/api/sizing/ring?"))).toBe(true);
  expect(calls.some((url) => url.includes("/api/cases"))).toBe(false);
});

it("can display the Arabic size guide and leave a size for later without contacting chat", () => {
  const fetcher = vi.fn(() => Promise.resolve(new Response("{}", { status: 200 })));
  vi.stubGlobal("fetch", fetcher);
  render(<MemoryRouter><SizePortal /></MemoryRouter>);

  fireEvent.click(screen.getByRole("button", { name: "عربي" }));
  expect(screen.getByRole("main").getAttribute("dir")).toBe("rtl");
  fireEvent.click(screen.getByRole("button", { name: /اعرف مقاس الخاتم/ }));
  fireEvent.click(screen.getByRole("button", { name: /سأحدده لاحقاً/ }));

  expect(screen.getByText(/يمكنك تحديد مقاسك لاحقاً/)).toBeTruthy();
  expect(fetcher).not.toHaveBeenCalled();
});
