import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import FitCard from "./FitCard";
import PhotoAnalysis from "./PhotoAnalysis";

afterEach(cleanup);

const fit = {
  overall: "away",
  budget: { budget: "8000", total_low: "8925.00", total_high: "10234.88", status: "over", over_by: "925.00", over_pct: "12" },
  checks: [
    { field: "karat", label: "Karat", wanted: "24K", got: "24K", status: "match" },
    { field: "colour", label: "Gold colour", wanted: "rose", got: "white", status: "differs" },
    { field: "size", label: "Size", wanted: "decide later", got: "to be confirmed with the customer", status: "unknown" },
  ],
};

it("says plainly when a quote is over the customer's budget, and by how much", () => {
  render(<FitCard fit={fit} total={{ low: "8925.00", high: "10234.88" }} />);
  expect(screen.getByText("Away from the request")).toBeTruthy();
  expect(screen.getByRole("status").textContent).toMatch(/Over the budget by AED 925\.00 \(12%\)/);
  expect(screen.getByText("AED 8,000.00")).toBeTruthy();
  expect(screen.getByText("AED 8,925.00 to 10,234.88")).toBeTruthy();
});

it("lists each detail the customer asked for next to what the quote has, and marks differences", () => {
  render(<FitCard fit={fit} total={{ low: "1", high: "1" }} />);
  const row = screen.getByText("Gold colour").closest("tr") as HTMLElement;
  expect(within(row).getByText("rose")).toBeTruthy();
  expect(within(row).getByText("white")).toBeTruthy();
  expect(row.className).toMatch(/flagged/);
  expect(within(screen.getByText("Size").closest("tr") as HTMLElement).getByLabelText("to confirm")).toBeTruthy();
});

it("a quote inside the budget reads as close", () => {
  render(<FitCard fit={{ overall: "close", budget: { ...fit.budget, status: "within", over_by: null, over_pct: null }, checks: [] }} total={{ low: "1", high: "2" }} />);
  expect(screen.getByText("Close to the customer's request")).toBeTruthy();
  expect(screen.getByText(/Within the budget/)).toBeTruthy();
});

const ann = [
  { kind: "piece", field: "piece_type", label: "Piece (separated from the background)", x: 0.1, y: 0.1, w: 0.8, h: 0.8 },
  { kind: "metal", field: "colour", label: "Rose-gold metal", tone: "rose", x: 0.2, y: 0.2, w: 0.6, h: 0.6 },
  { kind: "centre_stone", field: "centre_stone", label: "Likely centre stone (the largest)", x: 0.4, y: 0.1, w: 0.2, h: 0.2 },
  { kind: "stone", field: "side_stones", label: "Small stone", x: 0.3, y: 0.3, w: 0.05, h: 0.05 },
  { kind: "stone", field: "side_stones", label: "Small stone", x: 0.5, y: 0.3, w: 0.05, h: 0.05 },
];

it("draws a box for everything the analysis found on the photo and lists the groups", () => {
  const { container } = render(<PhotoAnalysis url="blob:x" annotations={ann} verification="confirmed" />);
  expect(container.querySelectorAll(".abox").length).toBe(5);
  const legend = screen.getByRole("list", { name: "What the analysis found" });
  expect(within(legend).getByText("Centre stone")).toBeTruthy();
  expect(within(legend).getByText("2 small stones")).toBeTruthy();
  const box = container.querySelector(".abox.ab-centre_stone") as HTMLElement;
  expect(box.style.left).toBe("40%");
  expect(box.style.width).toBe("20%");
});

it("a group can be switched off and its boxes disappear", () => {
  const { container } = render(<PhotoAnalysis url="blob:x" annotations={ann} verification="confirmed" />);
  fireEvent.click(within(screen.getByText("Small stones").closest("li") as HTMLElement).getByRole("checkbox"));
  expect(container.querySelectorAll(".abox.ab-stone").length).toBe(0);
  expect(container.querySelectorAll(".abox").length).toBe(3);
});

it("shows only the photo finding groups that passed the vision cross-check", () => {
  const { container } = render(<PhotoAnalysis url="blob:x" annotations={ann.slice(0, 2)} verification="review" />);
  expect(container.querySelectorAll(".abox").length).toBe(2);
  expect(screen.queryByText("Centre stone")).toBeNull();
  expect(screen.getByText("Piece")).toBeTruthy();
  expect(screen.getByText("Metal colour")).toBeTruthy();
  expect(screen.getByRole("status").textContent).toMatch(/some findings need manual review/i);
});

it("hides all photo findings when the vision check is unavailable", () => {
  const { container } = render(<PhotoAnalysis url="blob:x" annotations={ann} verification="unavailable" />);
  expect(container.querySelectorAll(".abox").length).toBe(0);
  expect(screen.queryByText("Centre stone")).toBeNull();
  expect(screen.getByRole("status").textContent).toMatch(/unavailable/i);
});

it("tells the jeweller whether the customer said the budget is fixed or flexible", () => {
  const { rerender } = render(<FitCard fit={{ ...fit, budget: { ...fit.budget, flex: "fixed" } }} total={{ low: "1", high: "2" }} />);
  expect(screen.getByText(/budget is fixed: they do not want to go over it/)).toBeTruthy();
  rerender(<FitCard fit={{ ...fit, budget: { ...fit.budget, flex: "flexible" } }} total={{ low: "1", high: "2" }} />);
  expect(screen.getByText(/budget is flexible: there is some room/)).toBeTruthy();
});
