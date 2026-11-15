import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import PhotoDrop, { validatePhoto } from "./PhotoDrop";

function Harness({ onErr }: { onErr: (m: string) => void }) {
  const [f, setF] = useState<File | null>(null);
  return <PhotoDrop file={f} onChange={setF} onError={onErr} />;
}

const png = () => new File([new Uint8Array(2048)], "ring.png", { type: "image/png" });

beforeEach(() => {
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:x", revokeObjectURL: () => undefined }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("accepts a dropped image, shows it, and lets you remove it", () => {
  render(<Harness onErr={() => undefined} />);
  fireEvent.drop(screen.getByTestId("dropzone"), { dataTransfer: { files: [png()] } });
  expect(screen.getByText(/ring\.png/)).toBeTruthy();
  expect(screen.getByAltText("Chosen photo preview")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Remove" }));
  expect(screen.getByTestId("dropzone")).toBeTruthy();
});

it("accepts a file chosen with the picker", () => {
  render(<Harness onErr={() => undefined} />);
  fireEvent.change(screen.getByLabelText("Reference photo"), { target: { files: [png()] } });
  expect(screen.getByText(/ring\.png/)).toBeTruthy();
});

it("highlights while dragging over and clears when the drag leaves", () => {
  render(<Harness onErr={() => undefined} />);
  const zone = screen.getByTestId("dropzone");
  fireEvent.dragOver(zone);
  expect(zone.className).toContain("over");
  fireEvent.dragLeave(zone);
  expect(zone.className).not.toContain("over");
});

it("rejects the wrong type and oversize files with a message and keeps nothing", () => {
  const errors: string[] = [];
  render(<Harness onErr={(m) => errors.push(m)} />);
  fireEvent.drop(screen.getByTestId("dropzone"), { dataTransfer: { files: [new File(["x"], "a.pdf", { type: "application/pdf" })] } });
  expect(errors[errors.length - 1]).toMatch(/JPEG, PNG or WebP/);
  const big = new File([new Uint8Array(9 * 1024 * 1024)], "big.png", { type: "image/png" });
  fireEvent.drop(screen.getByTestId("dropzone"), { dataTransfer: { files: [big] } });
  expect(errors[errors.length - 1]).toMatch(/8 MB/);
  expect(screen.queryByText(/big\.png/)).toBeNull();
});

it("validatePhoto mirrors the server rules", () => {
  expect(validatePhoto(png())).toBe("");
  expect(validatePhoto(new File(["x"], "a.gif", { type: "image/gif" }))).not.toBe("");
});
