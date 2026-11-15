import { describe, expect, it } from "vitest";
import { photoFileName } from "./api";

const BS = String.fromCharCode(92);

describe("photoFileName", () => {
  it("takes the file name from a Windows path with backslashes", () => {
    const stored = ["var", "media", "uploads", "481a37c757034ba990898b0a61feee0b.jpg"].join(BS);
    expect(photoFileName(stored)).toBe("481a37c757034ba990898b0a61feee0b.jpg");
  });
  it("takes the file name from a forward-slash path or a bare name", () => {
    expect(photoFileName("var/media/uploads/a.png")).toBe("a.png");
    expect(photoFileName("a.png")).toBe("a.png");
  });
});
