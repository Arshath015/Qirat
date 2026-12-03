import { expect, it, vi } from "vitest";
import { createTestRecording } from "./testRecorder";

it("keeps card data and embeds local and stock images in the recording", async () => {
  const image = new Blob(["png"], { type: "image/png" });
  const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) =>
    new Response(image, { status: 200, headers: { "Content-Type": "image/png" } }));
  vi.stubGlobal("fetch", fetchMock);
  try {
    const recording = await createTestRecording("case-1", "secret-token", { status: "waiting_customer" }, [
      { direction: "in", body: "Here is the photo", photo_local: "blob:local-photo", has_image: true },
      { direction: "out", options: [{ sku: "stock-1", image_url: "/api/media/stock.png" }] },
      { direction: "out", quote: { ref: "Q-1", total_low: "1000" } },
    ], "  The assistant skipped the requested customization.  ");

    expect(recording.capture_errors).toEqual([]);
    expect(recording.issue_note).toBe("The assistant skipped the requested customization.");
    expect(typeof recording.messages[0].photo_data_url).toBe("string");
    expect(String(recording.messages[0].photo_data_url)).toMatch(/^data:image\/png;base64,/);
    expect((recording.messages[1].options as Record<string, unknown>[])[0].image_data_url).toMatch(/^data:image\/png;base64,/);
    expect(recording.messages[2].quote).toEqual({ ref: "Q-1", total_low: "1000" });
    expect(fetchMock.mock.calls[0][1]?.headers).toBeUndefined();
    expect(fetchMock.mock.calls[1][1]?.headers).toEqual({ "X-Case-Token": "secret-token" });
  } finally {
    vi.unstubAllGlobals();
  }
});

it("reports an image capture failure instead of silently claiming it was embedded", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("Not found", { status: 404 })));
  try {
    const recording = await createTestRecording("case-2", "token", null, [
      { direction: "in", photo_url: "/api/media/missing.png", has_image: true },
    ]);
    expect(recording.capture_errors).toEqual(["message[0].photo_url: HTTP 404"]);
    expect(recording.messages[0].photo_data_url).toBeUndefined();
    expect(recording.issue_note).toBeUndefined();
  } finally {
    vi.unstubAllGlobals();
  }
});
