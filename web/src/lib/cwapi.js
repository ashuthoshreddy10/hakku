// Caseworker API client and sign-in.
// Real mode: Cognito user pool (SRP, no password sent), ID token as the API's bearer token.
// Preview mode (no VITE_API_URL): one synthetic case whose data was produced by the real
// pipeline code (scripts/make_preview_fixture.py), plus any rider preview cases in this browser.
import { createPreviewCase, listPreviewCases } from "./mock.js";

const BASE = (import.meta.env.VITE_API_URL || "").replace(/\/$/, "");
const POOL = import.meta.env.VITE_USER_POOL_ID || "";
const CLIENT = import.meta.env.VITE_USER_POOL_CLIENT_ID || "";
export const isPreview = !BASE;

export class CwError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

// ---------------------------------------------------------------- auth (real)

let poolPromise;
function pool() {
  poolPromise ||= import("amazon-cognito-identity-js").then((m) => ({
    m, pool: new m.CognitoUserPool({ UserPoolId: POOL, ClientId: CLIENT }),
  }));
  return poolPromise;
}

async function idToken() {
  const { pool: p } = await pool();
  const user = p.getCurrentUser();
  if (!user) return null;
  return new Promise((resolve) => {
    user.getSession((err, session) => resolve(err || !session?.isValid() ? null : session.getIdToken().getJwtToken()));
  });
}

function groupsOf(token) {
  try {
    const payload = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
    return { email: payload.email, groups: payload["cognito:groups"] || [] };
  } catch {
    return { email: null, groups: [] };
  }
}

const realAuth = {
  async current() {
    const tok = await idToken();
    return tok ? groupsOf(tok) : null;
  },
  // Resolves {ok} or {newPassword: (pw) => Promise} for an admin-created account's first sign-in.
  async signIn(email, password) {
    const { m, pool: p } = await pool();
    const user = new m.CognitoUser({ Username: email, Pool: p });
    const details = new m.AuthenticationDetails({ Username: email, Password: password });
    return new Promise((resolve, reject) => {
      const callbacks = {
        onSuccess: () => resolve({ ok: true }),
        onFailure: (e) => reject(new CwError(401, e.message || "Sign-in failed")),
        newPasswordRequired: () => resolve({
          newPassword: (pw) => new Promise((res, rej) => user.completeNewPasswordChallenge(pw, {}, {
            onSuccess: () => res({ ok: true }), onFailure: (e) => rej(new CwError(400, e.message)),
          })),
        }),
      };
      user.authenticateUser(details, callbacks);
    });
  },
  async signOut() {
    const { pool: p } = await pool();
    p.getCurrentUser()?.signOut();
  },
};

async function call(method, path, body) {
  const tok = await idToken();
  if (!tok) throw new CwError(401, "Signed out. Sign in again.");
  let res;
  try {
    res = await fetch(BASE + path, {
      method, headers: { "content-type": "application/json", authorization: `Bearer ${tok}` },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new CwError(0, "No connection. Try again.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new CwError(res.status, data.error || res.statusText);
  return data;
}

const realApi = {
  queue: () => call("GET", "/queue"),
  createCase: (label) => call("POST", "/cases", { label }),
  getCase: (id) => call("GET", `/cases/${id}`),
  approve: (id, body) => call("POST", `/cases/${id}/approve`, body),
  filed: (id, body) => call("POST", `/cases/${id}/filed`, body),
};

// ---------------------------------------------------------------- preview

const STATE = "hakku-cw-preview";
let fixture;
const loadFixture = async () => (fixture ||= (await import("./fixtures/caseworker.json")).default);
const pstate = () => JSON.parse(sessionStorage.getItem(STATE) || '{"stage":"review"}');
const psave = (s) => sessionStorage.setItem(STATE, JSON.stringify(s));
const pause = (ms) => new Promise((r) => setTimeout(r, ms));

const previewAuth = {
  current: async () => (sessionStorage.getItem("hakku-cw-signed-in") ? { email: "preview caseworker", groups: ["caseworker"] } : null),
  signIn: async () => { sessionStorage.setItem("hakku-cw-signed-in", "1"); return { ok: true }; },
  signOut: async () => sessionStorage.removeItem("hakku-cw-signed-in"),
};

function fixtureCase(f, s) {
  const snap = structuredClone(f[s.stage]);
  if (s.review && snap.review) snap.review = { ...snap.review, ...s.review };
  snap.preview = { fixture: true, filed_example: f.filed_example };
  return snap;
}

const previewApi = {
  async queue() {
    const f = await loadFixture();
    const snap = fixtureCase(f, pstate());
    const rows = [{
      case_id: snap.case.caseId, status: snap.case.status, status_label: snap.status_label, synthetic: true,
      label: snap.case.label, language: snap.case.language, next_deadline: snap.case.nextDeadline,
      updated_at: snap.case.updatedAt, escalated: false,
    }];
    for (const c of listPreviewCases()) {
      rows.push({ case_id: c.id, status: c.status, status_label: c.status, synthetic: true,
        label: "Rider preview case (this browser)", language: c.language || null, next_deadline: null,
        updated_at: new Date(c.createdAt).toISOString(), escalated: false });
    }
    return { cases: rows };
  },
  async createCase() {
    await pause(200);
    const { id, token } = createPreviewCase();
    return { case_id: id, rider_link: `${window.location.origin}/r/${id}#t=${token}`, synthetic: true,
      link_expires_at: new Date(Date.now() + 3 * 864e5).toISOString() };
  },
  async getCase(id) {
    await pause(150);
    const f = await loadFixture();
    if (id === f.case_id) return fixtureCase(f, pstate());
    const c = listPreviewCases().find((x) => x.id === id);
    if (!c) throw new CwError(404, "case not found");
    return {
      case: { caseId: c.id, status: c.status, synthetic: true, label: "Rider preview case (this browser)", language: c.language },
      status_label: c.status, evidence: c.evidence.map((e) => ({ evidenceId: e.evidence_id, type: e.type,
        contentType: e.content_type, state: e.state, sha256: e.sha256, duplicateOf: e.duplicate_of })),
      facts: {}, proposals: {}, extractions: [], transcripts: [], rules: null, drafts: {}, review: null, filing: null,
      events: [], chain: null, preview: { fixture: false },
    };
  },
  async approve(id, body) {
    await pause(300);
    const f = await loadFixture();
    const s = pstate();
    if (id !== f.case_id || s.stage !== "review") throw new CwError(409, "case is not waiting for review");
    if (body.identity_verified !== true) throw new CwError(400, "verify the rider's identity first");
    const needed = f.review.rules.result.judgment_items.map((j) => j.id);
    const missing = needed.filter((j) => !body.judgments?.[j]?.view);
    if (missing.length) throw new CwError(400, `give a view on every judgment item: ${missing.join(", ")}`);
    if (body.overrides && Object.keys(body.overrides).length) {
      throw new CwError(400, "Preview: overrides re-run the rule engine on the server. Connect the backend to use them.");
    }
    psave({ stage: "ready", review: { identityMethod: body.identity_method, judgments: body.judgments } });
    return { status: "ready_for_filing" };
  },
  async filed(id, body) {
    await pause(300);
    const f = await loadFixture();
    const s = pstate();
    if (id !== f.case_id || s.stage !== "ready") throw new CwError(409, "case is not ready for filing");
    if (!body.reference) throw new CwError(400, "reference is required");
    if (body.filed_at !== f.filed_example.filed_at) {
      throw new CwError(400, `Preview: post-filing deadlines were computed in advance for a filing at ${f.filed_example.filed_at}. Use that time, or connect the backend.`);
    }
    psave({ ...s, stage: "filed" });
    return { status: "filed_acknowledgement_recorded" };
  },
  resetPreview: () => sessionStorage.removeItem(STATE),
};

export const auth = isPreview ? previewAuth : realAuth;
export const cwApi = isPreview ? previewApi : realApi;
