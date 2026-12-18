// Rider API client. With no VITE_API_URL, the app runs in local preview mode (mock.js):
// nothing leaves the browser, and the screens say so.
import * as mock from "./mock.js";

const BASE = (import.meta.env.VITE_API_URL || "").replace(/\/$/, "");
export const isMock = !BASE;

export class ApiError extends Error {
  constructor(status, message, extra = {}) {
    super(message);
    this.status = status;
    this.extra = extra;
  }
}

async function call(method, path, token, body) {
  let res;
  try {
    res = await fetch(BASE + path, {
      method,
      headers: { "content-type": "application/json", "x-hakku-link": token },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, data.error || res.statusText, data);
  return data;
}

const real = {
  getCase: (id, tok) => call("GET", `/r/cases/${id}`, tok),
  consent: (id, tok, body) => call("POST", `/r/cases/${id}/consent`, tok, body),
  answers: (id, tok, body) => call("POST", `/r/cases/${id}/answers`, tok, body),
  requestUpload: (id, tok, body) => call("POST", `/r/cases/${id}/evidence`, tok, body),
  submit: (id, tok) => call("POST", `/r/cases/${id}/submit`, tok, {}),
  confirm: (id, tok, body) => call("POST", `/r/cases/${id}/confirm`, tok, body),
  async uploadToS3(upload, file) {
    const form = new FormData();
    for (const [k, v] of Object.entries(upload.fields)) form.append(k, v);
    form.append("file", file); // must be last
    let res;
    try {
      res = await fetch(upload.url, { method: "POST", body: form });
    } catch {
      throw new ApiError(0, "network");
    }
    if (!res.ok) throw new ApiError(res.status, "upload rejected by storage");
  },
};

export const api = isMock ? mock.api : real;
export const createPreviewCase = mock.createPreviewCase;
