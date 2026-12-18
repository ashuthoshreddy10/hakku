// Local preview backend. Mirrors the rider API's responses and rules closely enough to
// exercise every screen without AWS. Data lives in this browser's localStorage only.
// Not used when VITE_API_URL is set.
import { sha256Hex, baseType, checkFile } from "./hash.js";

const KEY = "hakku-preview-cases";
const CONSENT = {
  version: "consent-v1",
  consent:
    "I agree that Hakku may store the screenshots and voice note I upload, read them with automated tools to suggest facts, and show them to the union caseworker handling my case. I will check every suggested fact before it is used. My files are kept in India. I can ask the union to delete my case.",
  union_authorisation:
    "I authorise the union to review my case and help me prepare a complaint. Nothing is sent to the platform or any authority without the caseworker's approval, and filing happens outside Hakku.",
  not_legal_advice:
    "Hakku is not legal advice. It checks the material you provide against published rules and cannot see the platform's side.",
  synthetic_badge: "SYNTHETIC CASE: dramatised",
};
const QUESTIONS = ["work_state", "platform", "action_type", "earlier_warning_reported", "registration_status"];
const LABELS = {
  draft: "Waiting for rider consent", intake: "Collecting evidence", processing: "Reading the evidence",
  waiting_for_rider_confirmation: "Waiting for rider to confirm facts",
  waiting_for_caseworker_review: "Waiting for caseworker review",
};
const READ_DELAY_MS = 2500; // stands in for the evidence-reading pipeline

// Fixed example suggestions: the preview has no model, so it does not pretend to read files.
function exampleProposals(c) {
  const img = c.evidence.find((e) => e.state === "sealed" && !e.duplicate_of && e.type !== "voice_note");
  const src = img ? img.evidence_id : null;
  const p = (name, value, quote, confidence, note = null) =>
    ({ name, value, source_evidence_id: value === null ? null : src, quote, confidence, note, alternatives: [] });
  return [
    p("notice_present", true, "", "high"),
    p("notice_datetime", "2026-12-31T21:40", "31 Dec, 9:40 PM", "high"),
    p("effective_datetime", "2026-12-31T21:40", "", "low", "Not stated; assumed to be when the message was sent."),
    p("reason_text", "Your account has been deactivated due to multiple customer complaints.",
      "deactivated due to multiple customer complaints", "high"),
    p("claimed_exception", "none", "", "medium"),
    p("notice_language", "en", "", "high"),
    { ...p("final_decision_present", false, "", "low", "No final decision was uploaded."), source_evidence_id: null },
  ];
}
const blobs = new Map(); // evidence id -> File, for this page session only

const load = () => JSON.parse(localStorage.getItem(KEY) || "{}");
const save = (all) => localStorage.setItem(KEY, JSON.stringify(all));
const hex = (n) => [...crypto.getRandomValues(new Uint8Array(n))].map((b) => b.toString(16).padStart(2, "0")).join("");

class MockError extends Error {
  constructor(status, message, extra = {}) {
    super(message);
    this.status = status;
    this.extra = extra;
  }
}

export function createPreviewCase() {
  const id = "c_" + hex(10);
  const token = hex(24);
  const all = load();
  all[id] = { id, token, status: "draft", evidence: [], answers: {}, createdAt: Date.now() };
  save(all);
  return { id, token };
}

function get(id, token) {
  const c = load()[id];
  if (!c || c.token !== token) throw new MockError(404, "case not found");
  return c;
}

function put(c) {
  const all = load();
  all[c.id] = c;
  save(all);
}

function view(c) {
  return {
    case_id: c.id,
    status: c.status,
    status_label: LABELS[c.status] || c.status,
    synthetic: true,
    badge: CONSENT.synthetic_badge,
    language: c.language || null,
    consent_recorded: !!c.consentAt,
    consent: c.consentAt ? null : CONSENT,
    rider_languages: c.riderLanguages || null,
    answers: c.answers,
    answers_complete: QUESTIONS.every((q) => q in c.answers),
    evidence: c.evidence.map((e) => ({ ...e })),
    facts_confirmed: !!c.confirmedAt,
    confirm: c.status === "waiting_for_rider_confirmation" && !c.confirmedAt ? {
      proposals: exampleProposals(c),
      evidence_urls: Object.fromEntries(c.evidence.filter((e) => blobs.has(e.evidence_id) && e.type !== "voice_note"
        && e.state === "sealed" && !e.duplicate_of)
        .map((e) => [e.evidence_id, URL.createObjectURL(blobs.get(e.evidence_id))])),
      transcript: null, manual_entry: [],
    } : undefined,
    preview: true,
  };
}

const delay = (ms) => new Promise((r) => setTimeout(r, ms));

function sniff(bytes) {
  const b = [...bytes];
  const s = String.fromCharCode(...b);
  if (b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) return "image/jpeg";
  if (b[0] === 0x89 && s.slice(1, 4) === "PNG") return "image/png";
  if (s.slice(0, 4) === "RIFF" && s.slice(8, 12) === "WEBP") return "image/webp";
  if (s.slice(0, 4) === "RIFF" && s.slice(8, 12) === "WAVE") return "audio/wav";
  if (s.startsWith("%PDF-")) return "application/pdf";
  if (b[0] === 0x1a && b[1] === 0x45 && b[2] === 0xdf && b[3] === 0xa3) return "audio/webm";
  if (s.startsWith("OggS")) return "audio/ogg";
  if (s.slice(4, 8) === "ftyp") return "audio/mp4";
  if (s.startsWith("ID3")) return "audio/mpeg";
  return null;
}

async function seal(id, token, evidenceId) {
  await delay(900);
  const c = get(id, token);
  const e = c.evidence.find((x) => x.evidence_id === evidenceId);
  const file = blobs.get(evidenceId);
  if (!e || !file) return;
  const digest = await sha256Hex(file);
  const head = new Uint8Array(await file.slice(0, 16).arrayBuffer());
  const sniffed = sniff(head);
  if (sniffed !== e.content_type) {
    Object.assign(e, { state: "rejected", reject_reason: `file content is ${sniffed || "unrecognised"}, declared ${e.content_type}` });
  } else {
    const dup = c.evidence.find((x) => x.evidence_id !== evidenceId && x.state === "sealed" && x.sha256 === digest);
    Object.assign(e, { state: "sealed", sha256: digest, duplicate_of: dup ? dup.evidence_id : null,
      matches_device_hash: e.device_sha256 ? e.device_sha256 === digest : null });
  }
  put(c);
}

export const api = {
  async getCase(id, token) {
    await delay(150);
    const c = get(id, token);
    if (c.status === "processing" && Date.now() - c.submittedAt > READ_DELAY_MS) {
      c.status = "waiting_for_rider_confirmation";
      put(c);
    }
    return view(c);
  },
  async confirm(id, token, body) {
    await delay(300);
    const c = get(id, token);
    if (c.status !== "waiting_for_rider_confirmation" || c.confirmedAt) throw new MockError(409, "facts can be confirmed only once");
    for (const r of ["notice_present", "claimed_exception", "final_decision_present"]) {
      if (body.facts?.[r]?.value === null || body.facts?.[r]?.value === undefined) throw new MockError(400, `${r} must be answered`);
    }
    Object.assign(c, { facts: body.facts, confirmedAt: Date.now(), status: "waiting_for_caseworker_review" });
    put(c);
    return view(c);
  },
  async consent(id, token, body) {
    await delay(200);
    const c = get(id, token);
    if (c.status !== "draft") throw new MockError(409, "consent already recorded");
    if (body.consent !== true || body.union_authorisation !== true) throw new MockError(400, "both needed");
    Object.assign(c, { status: "intake", consentAt: Date.now(), language: body.language,
      riderLanguages: [...new Set(body.rider_languages)].sort() });
    put(c);
    return view(c);
  },
  async answers(id, token, body) {
    await delay(200);
    const c = get(id, token);
    if (c.status !== "intake") throw new MockError(409, "answers can be changed only before submission");
    Object.assign(c.answers, body);
    put(c);
    return view(c);
  },
  async requestUpload(id, token, body) {
    await delay(150);
    const c = get(id, token);
    if (c.status !== "intake") throw new MockError(409, "uploads closed");
    const evidence_id = "ev_" + hex(6);
    c.evidence.push({ evidence_id, type: body.type, content_type: baseType(body.content_type),
      state: "pending_upload", device_sha256: body.sha256 || null, sha256: null, duplicate_of: null,
      matches_device_hash: null, reject_reason: null });
    put(c);
    return { evidence_id, upload: { url: "preview://local", fields: { id, token, evidence_id } } };
  },
  async uploadToS3(upload, file) {
    const { id, token, evidence_id } = upload.fields;
    const c = get(id, token);
    const e = c.evidence.find((x) => x.evidence_id === evidence_id);
    if (checkFile(e.type, file)) throw new MockError(400, "rejected by storage");
    blobs.set(evidence_id, file);
    await delay(500);
    seal(id, token, evidence_id);
  },
  async submit(id, token) {
    await delay(300);
    const c = get(id, token);
    const sealed = c.evidence.filter((e) => e.state === "sealed" && !e.duplicate_of);
    if (c.status !== "intake" || sealed.length < 1) throw new MockError(409, "at least one sealed evidence file is needed");
    c.status = "processing";
    c.submittedAt = Date.now();
    put(c);
    return view(c);
  },
};

// For the caseworker preview console: rider preview cases created in this browser.
export function listPreviewCases() {
  return Object.values(load()).sort((a, b) => b.createdAt - a.createdAt);
}
