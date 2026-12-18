import { describe, expect, it } from "vitest";
import { STRINGS, translator } from "./i18n.js";
import { checkFile } from "./hash.js";

describe("translations", () => {
  for (const lang of ["te", "hi"]) {
    it(`${lang} has every English key`, () => {
      const missing = Object.keys(STRINGS.en).filter((k) => !(k in STRINGS[lang]));
      expect(missing).toEqual([]);
    });
  }
  it("never uses words Hakku must not say", () => {
    const all = JSON.stringify(STRINGS).toLowerCase();
    for (const w of ["illegal", "unlawful", "violation", "guilty"]) expect(all).not.toContain(w);
  });
  it("fills variables", () => {
    expect(translator("en")("step", { n: 2 })).toBe("Step 2 of 4");
  });
});

describe("file checks mirror the backend limits", () => {
  const f = (type, size) => ({ type, size });
  it("accepts a screenshot", () => expect(checkFile("block_notice", f("image/png", 1000))).toBeNull());
  it("refuses gif and heic", () => {
    expect(checkFile("block_notice", f("image/gif", 10))).toBe("badFileType");
    expect(checkFile("block_notice", f("image/heic", 10))).toBe("badFileType");
  });
  it("refuses audio as a screenshot and images as a voice note", () => {
    expect(checkFile("chat", f("audio/webm", 10))).toBe("badFileType");
    expect(checkFile("voice_note", f("image/jpeg", 10))).toBe("badFileType");
  });
  it("accepts recorder output with codec parameters", () =>
    expect(checkFile("voice_note", f("audio/webm;codecs=opus", 10))).toBeNull());
  it("enforces size", () => {
    expect(checkFile("block_notice", f("image/jpeg", 8 * 1024 * 1024 + 1))).toBe("fileTooBig");
    expect(checkFile("voice_note", f("audio/mp4", 10 * 1024 * 1024 + 1))).toBe("fileTooBig");
  });
});
