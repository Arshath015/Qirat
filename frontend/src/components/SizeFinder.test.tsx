import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import SizeFinder from "./SizeFinder";

const json = (b: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(b), { status }));
let calls: string[];
beforeEach(() => {
  calls = [];
  vi.stubGlobal("fetch", vi.fn((url: string) => {
    calls.push(url);
    if (url.includes("/sizing/ring") && url.includes("diameter_mm=1")) return json({ kind: "ring", us: "7", eu: "54.5", diameter_mm: 17, circumference_mm: 53.4 });
    if (url.includes("/sizing/ring") && url.includes("circumference_mm=54")) return json({ kind: "ring", us: "7", eu: "54.5", diameter_mm: 17.3, circumference_mm: 54 });
    if (url.includes("/sizing/ring")) return json({ detail: "A ring's inside diameter is between 12 and 24 mm." }, 422);
    if (url.includes("/sizing/bangle")) return json({ kind: "bangle", size_in: "2.4", diameter_mm: 61, size_mm: 61 });
    return json({}, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const next = () => fireEvent.click(screen.getByRole("button", { name: "Next" }));  // step 1 is matching a bank card
const mount = (piece: "ring" | "bangle" = "ring", lang: "en" | "ar" = "en") => {
  const onUse = vi.fn(), onLater = vi.fn(), onClose = vi.fn();
  render(<SizeFinder piece={piece} lang={lang} onUse={onUse} onLater={onLater} onClose={onClose} />);
  return { onUse, onLater, onClose };
};

it("shows the size for the circle the customer matched to their ring, and sends it as a message", async () => {
  const { onUse } = mount();
  next();
  expect(await screen.findByText("Ring size 7")).toBeTruthy();
  expect(calls.some((c) => c.includes("/sizing/ring?diameter_mm=17"))).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Use this size" }));
  expect(onUse).toHaveBeenCalledWith("My ring size is 7");
});

it("changing the slider asks the server again", async () => {
  mount();
  next();
  await screen.findByText("Ring size 7");
  fireEvent.change(screen.getByLabelText("Inside diameter (mm)"), { target: { value: "18.2" } });
  await waitFor(() => expect(calls.some((c) => c.includes("diameter_mm=18.2"))).toBe(true));
});

it("measuring a strip round the finger works from millimetres", async () => {
  const { onUse } = mount();
  fireEvent.click(screen.getByRole("tab", { name: "Measure my finger" }));
  fireEvent.change(screen.getByLabelText(/Length around your finger/), { target: { value: "54" } });
  expect(await screen.findByText("Ring size 7")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Use this size" }));
  expect(onUse).toHaveBeenCalledWith("My ring size is 7");
});

it("an impossible measurement shows the server's message and cannot be used", async () => {
  mount();
  fireEvent.click(screen.getByRole("tab", { name: "Measure my finger" }));
  fireEvent.change(screen.getByLabelText(/Length around your finger/), { target: { value: "5" } });
  expect((await screen.findByRole("alert")).textContent).toMatch(/between 12 and 24/);
  expect((screen.getByRole("button", { name: "Use this size" }) as HTMLButtonElement).disabled).toBe(true);
});

it("the bangle finder reports the standard size in inches", async () => {
  const { onUse } = mount("bangle");
  next();
  expect(await screen.findByText("Bangle size 2.4")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Use this size" }));
  expect(onUse).toHaveBeenCalledWith("My bangle size is 2.4");
});

it("decide later sends the words that leave the size for the jeweller; Escape closes", async () => {
  const { onLater, onClose } = mount();
  next();
  await screen.findByText("Ring size 7");
  fireEvent.click(screen.getByRole("button", { name: /decide later/ }));
  expect(onLater).toHaveBeenCalledWith("I don't know my size, I will decide later");
  fireEvent.keyDown(window, { key: "Escape" });
  expect(onClose).toHaveBeenCalled();
});

it("the Arabic sheet reads right to left with Arabic text", async () => {
  mount("ring", "ar");
  fireEvent.click(screen.getByRole("button", { name: "التالي" }));
  expect(await screen.findByText("مقاس الخاتم 7")).toBeTruthy();
  expect(screen.getByRole("dialog").getAttribute("dir")).toBe("rtl");
});

it("the first step is only the card: no size is offered until the customer has matched it", async () => {
  mount();
  expect(screen.getByText(/bank card/)).toBeTruthy();
  expect(screen.queryByText("Ring size 7")).toBeNull();
  expect((screen.getByRole("button", { name: "Use this size" }) as HTMLButtonElement).disabled).toBe(true);
});
