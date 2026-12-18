// SHA-256 of a file in the browser. The server hashes the stored copy again and records
// whether the two match, so the rider's phone and the evidence store agree on the bytes.
export async function sha256Hex(blob) {
  const buf = await blob.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", buf);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export function baseType(contentType) {
  return (contentType || "").split(";")[0].trim().toLowerCase();
}

// Mirrors hakku_store/evidence.py so the rider hears about a bad file before uploading.
const MB = 1024 * 1024;
export const IMAGE_OR_PDF = { "image/jpeg": 8 * MB, "image/png": 8 * MB, "image/webp": 8 * MB, "application/pdf": 8 * MB };
export const AUDIO = { "audio/webm": 10 * MB, "audio/ogg": 10 * MB, "audio/mp4": 10 * MB, "audio/mpeg": 10 * MB, "audio/wav": 10 * MB };

export function checkFile(type, file) {
  const table = type === "voice_note" ? AUDIO : IMAGE_OR_PDF;
  const ct = baseType(file.type);
  if (!(ct in table)) return "badFileType";
  if (file.size > table[ct]) return "fileTooBig";
  if (file.size < 1) return "badFileType";
  return null;
}
