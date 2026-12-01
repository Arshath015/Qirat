import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import SizeFinder from "./SizeFinder";

const json = (b: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(b), { status }));
let calls: string[];
beforeEach(() => {
  calls = [];
  vi.stubGlobal("fetch", vi.fn((url: string) => {
    calls.push(url);
    if (url.includes("/sizing/ring") && url.includes("diameter_mm=17.5")) return json({ kind: "ring", us: "7", eu: "55", diameter_mm: 17.5, circumference_mm: 55 });
    if (url.includes("/sizing/ring") && url.includes("circumference_mm=55")) return json({ kind: "ring", us: "7", eu: "55", diameter_mm: 17.5, circumference_mm: 55 });
    if (url.includes("/sizing/ring") && url.includes("circumference_mm=54")) return json({ kind: "ring", us: "7", eu: "54.5", diameter_mm: 17.3, circumference_mm: 54 });
    if (url.includes("/sizing/ring")) return json({ detail: "A ring's inside diameter is between 12 and 24 mm." }, 422);
    if (url.includes("/sizing/bangle")) return json({ kind: "bangle", size_in: "2.4", diameter_mm: 61, size_mm: 61 });
    return json({}, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const mount = (piece: "ring" | "bangle" = "ring", lang: "en" | "ar" = "en") => {
  const onUse = vi.fn(), onLater = vi.fn(), onClose = vi.fn();
  render(<SizeFinder piece={piece} lang={lang} onUse={onUse} onLater={onLater} onClose={onClose} />);
  return { onUse, onLater, onClose };
};

it("converts a measured ring inside diameter and reports both US and EU sizes", async () => {
  const { onUse } = mount();
  fireEvent.change(screen.getByLabelText("Inside diameter of my ring (mm)"), { target: { value: "17.5" } });
  expect(await screen.findByText("Ring size US 7 · EU 55")).toBeTruthy();
  expect(screen.getByText("Inside diameter 17.5 mm · circumference 55 mm")).toBeTruthy();
  expect(calls.some((c) => c.includes("diameter_mm=17.5"))).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Use this size" }));
  expect(onUse).toHaveBeenCalledWith("My ring size is US 7 (EU 55)");
});

it("a 55 mm finger circumference stays 55 mm and is not mistaken for a 24 mm diameter", async () => {
  const { onUse } = mount();
  fireEvent.click(screen.getByRole("tab", { name: "Measure my finger" }));
  fireEvent.change(screen.getByLabelText("Length around my finger (mm)"), { target: { value: "55" } });
  expect(await screen.findByText("Ring size US 7 · EU 55")).toBeTruthy();
  expect(screen.getByText("Inside diameter 17.5 mm · circumference 55 mm")).toBeTruthy();
  expect(calls.some((c) => c.includes("circumference_mm=55"))).toBe(true);
  expect(calls.some((c) => c.includes("diameter_mm=24"))).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Use this size" }));
  expect(onUse).toHaveBeenCalledWith("My ring size is US 7 (EU 55)");
});

it("rejects a circumference entered as a ring's inside diameter and explains the correct method", async () => {
  mount();
  fireEvent.change(screen.getByLabelText("Inside diameter of my ring (mm)"), { target: { value: "55" } });
  expect(await screen.findByText(/If 55 mm is the length around your finger/)).toBeTruthy();
  expect(calls).toHaveLength(0);
});

it("changing the measured diameter asks the server again", async () => {
  mount();
  fireEvent.change(screen.getByLabelText("Inside diameter of my ring (mm)"), { target: { value: "17.5" } });
  await screen.findByText("Ring size US 7 · EU 55");
  fireEvent.change(screen.getByLabelText("Inside diameter of my ring (mm)"), { target: { value: "18.2" } });
  await waitFor(() => expect(calls.some((c) => c.includes("diameter_mm=18.2"))).toBe(true));
});

it("measuring a strip round the finger works from millimetres", async () => {
  const { onUse } = mount();
  fireEvent.click(screen.getByRole("tab", { name: "Measure my finger" }));
  fireEvent.change(screen.getByLabelText(/Length around my finger/), { target: { value: "54" } });
  expect(await screen.findByText("Ring size US 7 · EU 54.5")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Use this size" }));
  expect(onUse).toHaveBeenCalledWith("My ring size is US 7 (EU 54.5)");
});

it("an impossible finger measurement shows guidance and cannot be used", async () => {
  mount();
  fireEvent.click(screen.getByRole("tab", { name: "Measure my finger" }));
  fireEvent.change(screen.getByLabelText(/Length around my finger/), { target: { value: "5" } });
  expect((await screen.findByRole("alert")).textContent).toMatch(/circumference from 38 to 76 mm/);
  expect((screen.getByRole("button", { name: "Use this size" }) as HTMLButtonElement).disabled).toBe(true);
});

it("the bangle finder converts a measured inside diameter", async () => {
  const { onUse } = mount("bangle");
  fireEvent.change(screen.getByLabelText("Inside diameter of my bangle (mm)"), { target: { value: "61" } });
  expect(await screen.findByText("Bangle size 2.4")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Use this size" }));
  expect(onUse).toHaveBeenCalledWith("My bangle size is 2.4");
});

it("decide later sends the words that leave the size for the jeweller; Escape closes", async () => {
  const { onLater, onClose } = mount();
  fireEvent.click(screen.getByRole("button", { name: /decide later/ }));
  expect(onLater).toHaveBeenCalledWith("I don't know my size, I will decide later");
  fireEvent.keyDown(window, { key: "Escape" });
  expect(onClose).toHaveBeenCalled();
});

it("the Arabic sheet reads right to left with Arabic text", async () => {
  mount("ring", "ar");
  fireEvent.click(screen.getByRole("tab", { name: "قياس إصبعي" }));
  fireEvent.change(screen.getByLabelText("الطول حول إصبعي (مم)"), { target: { value: "55" } });
  expect(await screen.findByText("مقاس الخاتم US 7 · EU 55")).toBeTruthy();
  expect(screen.getByRole("dialog").getAttribute("dir")).toBe("rtl");
});

it("uses no camera or card-calibration step", () => {
  mount();
  expect(screen.getByRole("tab", { name: "Measure a ring I own" })).toBeTruthy();
  expect(screen.queryByRole("tab", { name: /camera|كاميرا/i })).toBeNull();
  expect(screen.queryByText(/bank card/)).toBeNull();
});
