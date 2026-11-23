import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import BundlePanel from "./BundlePanel";

afterEach(cleanup);

const opt = (option: string, id: string, label: string, low: string) => ({
  option, quote_id: id, status: "pending_approval", kind: "range", version: 1, total_low: low, total_high: low, flags: ["bundle:" + option], ack_required: [], label,
});
const bundle = { id: "B-1", kind: "karats", status: "pending", this: "custom", decided_by: null, options: [opt("custom", "Q-1", "9K", "1200.00"), opt("stock", "Q-2", "18K", "2400.00")] };

it("a karat comparison is named by its karats, has no stock piece and says so", () => {
  render(<MemoryRouter><BundlePanel bundle={bundle} quoteId="Q-1" busy={false} onDecide={vi.fn()} /></MemoryRouter>);
  expect(screen.getByRole("heading", { name: "9K and 18K options" })).toBeTruthy();
  expect(screen.getByText("9K gold")).toBeTruthy();
  expect(screen.getByText("18K gold")).toBeTruthy();
  expect(screen.getByText(/same piece in two karats/)).toBeTruthy();
  expect(screen.queryByText(/Stock piece/)).toBeNull();
  expect(screen.queryByText("Custom estimate")).toBeNull();
});
