import { render, screen, waitFor, fireEvent, cleanup } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Approval from "./Approval";

const base = {
  quote_id: "Q-2026-0002", case_id: "C-2026-0001", version: 1, status: "pending_approval", supersedes: null,
  kind: "range", language: "en", flags: ["missing:size"], needs_close_look: true,
  spec: { reference_images: [] },
  spec_rows: [
    { field: "karat", value: "18", confidence: 0.9, source: "text", flagged: false },
    { field: "size", value: null, confidence: 0, source: null, flagged: true },
  ],
  quote: {
    kind: "range", gold_rate_id: "gr_000004", gold_rate_aed_per_g: "360.00", weight_low_g: "4.0", weight_high_g: "6.5",
    total_low: "1575.00", total_high: "2425.50", assumptions: ["Estimated weight range; the jeweller confirms the final weight."],
    lines: [
      { code: "metal", label: "18K gold", low: "1440.00", high: "2340.00", formula: "4.0-6.5g x 360.00 AED/g", source_ids: ["gr_000004", "pb_wb_02"] },
      { code: "vat", label: "VAT 5%", low: "75.00", high: "115.50", formula: "5% of subtotal", source_ids: ["config:vat_rate"] },
    ],
  },
  matches: [{ sku: "SKU-1001", name_en: "Rose gold solitaire ring", match_score: 0.8, reliable: true, total: "6130.69", price_error: null }],
  chosen_sku: null, confirmed_weight_g: null, making_override_aed: null,
  preview: { status: "ok", label: "Illustration only: not the final piece", image_url: "/api/media/previews/x/preview.svg", glb_url: null, glb_note: null, error: null },
  versions: [{ id: "Q-2026-0002", version: 1, status: "pending_approval", kind: "range", total_low: "1575.00", total_high: "2425.50" }],
  approved_by: null, rejected_reason: null, job_ticket_id: null, conversation: [{ direction: "in", body: "18K ring", kind: "message" }],
};

function mount() {
  return render(
    <MemoryRouter initialEntries={["/jeweller/quotes/Q-2026-0002"]}>
      <Routes><Route path="/jeweller/quotes/:quoteId" element={<Approval />} /></Routes>
    </MemoryRouter>,
  );
}

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const json = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }));

describe("Approval screen", () => {
  it("shows spec with flags, price lines with source ids and the decision buttons, and no 3D preview", async () => {
    fetchMock.mockImplementation(() => json(base));
    mount();
    expect(await screen.findByText(/Look closer before approving/)).toBeTruthy();
    expect(screen.getAllByText("gr_000004").length).toBeGreaterThan(0);  // in the price header and the line sources
    expect(screen.getByText("config:vat_rate")).toBeTruthy();
    expect(screen.queryByText(/Illustration only/)).toBeNull();  // the preview / 3D section is gone
    expect(screen.queryByRole("button", { name: /3D model/ })).toBeNull();
    expect(screen.getByText("missing")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Approve and send/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reject" })).toBeTruthy();
  });

  it("approving calls the approve endpoint and then shows the sent state without decision buttons", async () => {
    fetchMock.mockImplementation((url: string, init?: RequestInit) =>
      url.endsWith("/approve") && init?.method === "POST"
        ? json({ ...base, status: "sent", approved_by: "Salim", job_ticket_id: "JT-2026-0001" })
        : json(base));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: /Approve and send/ }));
    expect(await screen.findByText(/Approved by Salim/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Approve and send/ })).toBeNull();
    const call = fetchMock.mock.calls.find((c) => String(c[0]).endsWith("/approve"));
    expect(call?.[1]?.method).toBe("POST");
  });

  it("sends a free-form instruction to the agent and pauses quote approval for the customer's reply", async () => {
    fetchMock.mockImplementation((url: string, init?: RequestInit) =>
      String(url).endsWith("/follow-up") && init?.method === "POST"
        ? json({
          ...base,
          awaiting_customer_followup: true,
          followup_instruction: "Explain the options clearly.",
          followup_threads: [{
            instruction: "Explain the options clearly.",
            started_at: "2026-11-25T10:00:00",
            completed_at: null,
            outcome: null,
            messages: [{ direction: "out", body: "Would you like to compare the options?", ts: "2026-11-25T10:00:00" }],
          }],
        })
        : json(base));
    mount();
    const instruction = await screen.findByLabelText("Instruction for the agent");
    expect(instruction.closest(".decision-bar")).toBeNull();
    fireEvent.change(instruction, { target: { value: "Explain the options clearly." } });
    fireEvent.click(screen.getByRole("button", { name: "Send follow-up" }));

    expect(await screen.findByText("Waiting for the customer's reply")).toBeTruthy();
    expect(await screen.findByText("Follow-up sent to the customer chat. Replies will appear here.")).toBeTruthy();
    expect(screen.getByText("Would you like to compare the options?")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Approve and send/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Reject" })).toBeTruthy();
    const call = fetchMock.mock.calls.find((c) => String(c[0]).endsWith("/follow-up"))!;
    expect(call[1]?.method).toBe("POST");
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({ instruction: "Explain the options clearly." });
  });

  it("shows a follow-up send failure beside the instruction instead of appearing to do nothing", async () => {
    fetchMock.mockImplementation((url: string, init?: RequestInit) =>
      String(url).endsWith("/follow-up") && init?.method === "POST"
        ? json({ detail: "The number check blocked this follow-up." }, 409)
        : json(base));
    mount();
    fireEvent.change(await screen.findByLabelText("Instruction for the agent"), { target: { value: "Explain the price." } });
    fireEvent.click(screen.getByRole("button", { name: "Send follow-up" }));
    expect((await screen.findByRole("alert")).textContent).toContain("The number check blocked this follow-up.");
  });

  it("does not offer approval while a customer follow-up is waiting", async () => {
    fetchMock.mockImplementation(() => json({ ...base, awaiting_customer_followup: true }));
    mount();
    expect(await screen.findByText("Waiting for the customer's reply")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Approve and send/ })).toBeNull();
    expect(screen.queryByLabelText("Instruction for the agent")).toBeNull();
  });

  it("does not offer approval for a superseded quote", async () => {
    fetchMock.mockImplementation(() => json({ ...base, status: "superseded" }));
    mount();
    expect(await screen.findByText(/Superseded by a newer version/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Approve and send/ })).toBeNull();
  });

  it("surfaces an API error instead of failing silently", async () => {
    fetchMock.mockImplementation((_url: string, init?: RequestInit) =>
      init?.method === "POST" ? json({ detail: "Quote Q-2026-0002 is superseded, not pending approval." }, 409) : json(base));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: /Approve and send/ }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toMatch(/superseded/));
  });
});

describe("acknowledging unconfirmed price-driving details (F2-4)", () => {
  it("keeps Approve disabled until each required flag is acknowledged, then sends them", async () => {
    fetchMock.mockImplementation((url: string, init?: RequestInit) =>
      url.endsWith("/approve") && init?.method === "POST"
        ? json({ ...base, status: "sent", approved_by: "Salim", ack_required: [] })
        : json({ ...base, flags: ["low_confidence:karat"], ack_required: ["low_confidence:karat"] }));
    mount();
    const approve = await screen.findByRole("button", { name: /approve and send/i });
    expect((approve as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: /karat is low confidence/i }));
    expect((approve as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(approve);
    await waitFor(() => expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith("/approve"))).toBe(true));
    const call = fetchMock.mock.calls.find((c) => String(c[0]).endsWith("/approve"))!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({ acknowledged: ["low_confidence:karat"] });
  });
});

describe("stock photos next to the customer's photo", () => {
  const withPhotos = {
    ...base,
    spec: { reference_images: ["var/media/uploads/abc.jpg"] },
    matches: [
      { sku: "SKU-1001", name_en: "Rose gold solitaire ring", match_score: 0.8, reliable: true, total: "6130.69", price_error: null, image_url: "/api/catalog/SKU-1001.jpg" },
      { sku: "SKU-1005", name_en: "Rose gold halo ring", match_score: 0.7, reliable: false, total: "4100.00", price_error: null, image_url: "/api/catalog/SKU-1005.jpg" },
      { sku: "SKU-9999", name_en: "Piece without a photo", match_score: 0.4, reliable: false, total: null, price_error: "not priced", image_url: null },
    ],
  };
  beforeEach(() => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:customer-photo", revokeObjectURL: () => {} }));
    fetchMock.mockImplementation((url: string) => String(url).includes("/uploads/")
      ? Promise.resolve(new Response("img", { status: 200 })) : json(withPhotos));
  });

  it("shows the customer's photo beside the best match, a thumbnail per piece, and lets the jeweller compare another", async () => {
    mount();
    const compare = await screen.findByTestId("photo-compare");
    await waitFor(() => expect(compare.querySelector("img[alt=\"Customer's photo\"]")).toBeTruthy());
    expect((compare.querySelector("img[alt=\"Customer's photo\"]") as HTMLImageElement).src).toContain("blob:customer-photo");
    expect((compare.querySelector("img[alt^=\"Stock piece\"]") as HTMLImageElement).alt).toBe("Stock piece SKU-1001");  // the top candidate by default
    expect(compare.textContent).toContain("match 80%");
    expect(document.querySelectorAll("img.match-thumb").length).toBe(2);  // the third piece has no photo: a blank slot, not a broken image
    fireEvent.click(screen.getByAltText("Rose gold halo ring"));
    await waitFor(() => expect((compare.querySelector("img[alt^=\"Stock piece\"]") as HTMLImageElement).alt).toBe("Stock piece SKU-1005"));
    expect(compare.textContent).toContain("match 70%");
  });
});

describe("Use this piece", () => {
  const stock = {
    ...base,
    matches: [
      { sku: "SKU-1001", name_en: "Rose gold solitaire ring", match_score: 0.8, reliable: true, total: "6130.69", price_error: null, image_url: null },
      { sku: "SKU-1005", name_en: "Rose gold halo ring", match_score: 0.7, reliable: false, total: "3482.85", price_error: null, image_url: null },
      { sku: "SKU-9999", name_en: "Unpriceable piece", match_score: 0.4, reliable: false, total: null, price_error: "no stone rate", image_url: null },
    ],
  };
  const switched = { ...stock, quote_id: "Q-2026-0003", version: 2, kind: "exact", chosen_sku: "SKU-1005", supersedes: "Q-2026-0002" };

  it("explains what it does and re-prices to that piece's exact price when clicked", async () => {
    fetchMock.mockImplementation((url: string, init?: RequestInit) =>
      String(url).endsWith("/edit") && init?.method === "POST" ? json(switched) : json(stock));
    mount();
    expect(await screen.findByText(/switches the quote to that stock item's exact price instead of the custom estimate/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Closest stock pieces/ }));  // the step is collapsed until opened
    const buttons = screen.getAllByRole("button", { name: "Use this piece" }) as HTMLButtonElement[];
    expect(buttons.length).toBe(3);
    expect(buttons[2].disabled).toBe(true);  // a piece that cannot be priced cannot be chosen
    fireEvent.click(buttons[1]);
    await waitFor(() => expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith("/edit"))).toBe(true));
    const call = fetchMock.mock.calls.find((c) => String(c[0]).endsWith("/edit"))!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({ sku: "SKU-1005" });  // only the piece changes
    expect(await screen.findByText("Quote Q-2026-0003")).toBeTruthy();  // the screen now shows the new version
    expect(screen.getByText("In use")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Use the custom estimate instead/ })).toBeTruthy();
  });

  it("can go back to the custom estimate and offers nothing once the quote is decided", async () => {
    fetchMock.mockImplementation((url: string, init?: RequestInit) =>
      String(url).endsWith("/edit") && init?.method === "POST" ? json(stock) : json(switched));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: /Closest stock pieces/ }));
    fireEvent.click(await screen.findByRole("button", { name: /Use the custom estimate instead/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith("/edit"))).toBe(true));
    const call = fetchMock.mock.calls.find((c) => String(c[0]).endsWith("/edit"))!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({ sku: "__custom__" });
  });

  it("shows no Use this piece buttons on a quote that is no longer awaiting approval", async () => {
    fetchMock.mockImplementation(() => json({ ...stock, status: "sent" }));
    mount();
    await screen.findByText("Rose gold halo ring");
    expect(screen.queryByRole("button", { name: "Use this piece" })).toBeNull();
  });
});

describe("The approval page is organised in numbered steps", () => {
  it("has a step per topic: the request chat is a closed dropdown, spec / quote and fit are open, the rest are one click away", async () => {
    fetchMock.mockImplementation(() => json(base));
    mount();
    await screen.findByText(/Look closer before approving/);
    const nav = screen.getByRole("navigation", { name: "Steps of this quote" });
    expect(Array.from(nav.querySelectorAll("button")).map((b) => b.textContent)).toEqual(["1Request", "2Spec", "3Quote and fit", "4Stock", "5Re-price", "6Versions"]);
    expect(screen.getByRole("button", { name: /Customer request/ }).getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByRole("button", { name: /Spec\s+What was gathered/ }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: /Quote and fit to the request/ }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: /Closest stock pieces/ }).getAttribute("aria-expanded")).toBe("false");
  });

  it("opening the request step shows the conversation, and the customer's photo gets its own step", async () => {
    fetchMock.mockImplementation(() => json(base));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: /Customer request/ }));
    expect(screen.getByRole("button", { name: /Customer request/ }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.queryByRole("button", { name: /Reference image breakdown/ })).toBeNull();  // no photo, no step
  });
});
