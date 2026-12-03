import type { Json } from "../api";

export type TestRecording = {
  version: 1;
  case_id: string;
  recorded_at: string;
  conversation: Json;
  messages: Json[];
  capture_errors: string[];
  issue_note?: string;
};

function dataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => typeof reader.result === "string" ? resolve(reader.result) : reject(new Error("Image encoding failed."));
    reader.onerror = () => reject(reader.error ?? new Error("Image encoding failed."));
    reader.readAsDataURL(blob);
  });
}

export async function createTestRecording(caseId: string, token: string, view: Json | null, messages: Json[],
  issueNote = ""): Promise<TestRecording> {
  const imageCache = new Map<string, string>();
  const captureErrors: string[] = [];

  async function embed(source: string, label: string): Promise<string | undefined> {
    const cached = imageCache.get(source);
    if (cached) return cached;
    try {
      const local = source.startsWith("blob:") || source.startsWith("data:");
      const url = local ? null : new URL(source, window.location.href);
      const headers = url && url.origin === window.location.origin
        ? { "X-Case-Token": token } : undefined;
      const response = await fetch(source, { headers });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const blob = await response.blob();
      if (!blob.type.startsWith("image/")) throw new Error("The resource is not an image.");
      const encoded = await dataUrl(blob);
      imageCache.set(source, encoded);
      return encoded;
    } catch (error) {
      captureErrors.push(`${label}: ${error instanceof Error ? error.message : "image capture failed"}`);
      return undefined;
    }
  }

  async function enrich(value: unknown, path: string): Promise<unknown> {
    if (Array.isArray(value)) return Promise.all(value.map((item, index) => enrich(item, `${path}[${index}]`)));
    if (!value || typeof value !== "object") return value;
    const copy: Record<string, unknown> = { ...(value as Record<string, unknown>) };
    for (const [key, child] of Object.entries(copy)) {
      if (key === "photo_local" && typeof child === "string") {
        const embedded = await embed(child, `${path}.photo`);
        if (embedded) copy.photo_data_url = embedded;
        delete copy.photo_local;
      } else if (/(?:photo|image|preview)_url$/.test(key) && typeof child === "string") {
        const embedded = await embed(child, `${path}.${key}`);
        if (embedded) copy[key.replace(/_url$/, "_data_url")] = embedded;
      } else {
        copy[key] = await enrich(child, `${path}.${key}`);
      }
    }
    return copy;
  }

  const capturedMessages = await Promise.all(messages.map(async (message, index) =>
    await enrich(message, `message[${index}]`) as Json));
  const fields = ["status", "waiting", "language", "pending_fields", "quote_status", "finished", "outcome"];
  const conversation: Json = {};
  for (const field of fields) if (view && field in view) conversation[field] = view[field];
  const recording: TestRecording = {
    version: 1,
    case_id: caseId,
    recorded_at: new Date().toISOString(),
    conversation,
    messages: capturedMessages,
    capture_errors: captureErrors,
  };
  if (issueNote.trim()) recording.issue_note = issueNote.trim();
  return recording;
}
