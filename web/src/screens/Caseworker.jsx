import { SnowBand, SnowMark } from "./Winter.jsx";
import { useCallback, useEffect, useMemo, useState } from "react";
import { CwError, auth, cwApi, isPreview } from "../lib/cwapi.js";

// Caseworker console. English only. Hakku never files and never decides: this screen shows
// what the rider confirmed and what the rule engine found, and records the caseworker's
// own judgment, identity check, approval and the acknowledgement of a filing done elsewhere.

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export function fmt(v) {
  if (!v || typeof v !== "string") return v;
  const m = v.match(/^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/);
  if (!m) return v;
  return `${+m[3]} ${MONTHS[+m[2] - 1]} ${m[1]}${m[4] ? `, ${m[4]}:${m[5]}` : ""}`;
}
const stamp = (iso) => (iso ? new Date(iso).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" }) : "");

const FACT_LABELS = {
  work_state: "Works in Telangana", platform: "Platform", action_type: "What happened",
  earlier_warning_reported: "Rider reports an earlier warning", registration_status: "Board registration",
  notice_present: "Block message received", notice_datetime: "Message sent", effective_datetime: "Block took effect",
  reason_text: "Reason given", reasons_datetime: "Reasons received", claimed_exception: "Ground the platform claims",
  notice_language: "Message language", earlier_notice_datetime: "Earlier warning", final_decision_present: "Final decision received",
  filed_datetime: "Complaint filed",
};
const SOURCE_LABELS = { rider_answer: "Rider's answer", rider_statement: "Rider's statement",
  caseworker_acknowledgement: "Caseworker (acknowledgement)", consent: "Consent form" };
const ACTIONS = {
  case_created: "Case created", consent_recorded: "Consent and union authorisation recorded",
  answers_recorded: "Rider answered intake questions", upload_requested: "Upload requested",
  evidence_sealed: "Evidence hashed and locked", evidence_rejected: "Evidence rejected", submitted: "Rider submitted",
  evidence_read: "Evidence read (suggestions only)", voice_note_transcribed: "Voice note transcribed",
  voice_note_not_transcribed: "Voice note could not be transcribed",
  paused_for_rider_confirmation: "Waiting for rider to confirm", facts_confirmed: "Rider confirmed facts",
  rules_evaluated: "Rule engine ran", draft_prepared: "Packet drafted", drafts_verified: "Packet verified",
  paused_for_caseworker_approval: "Waiting for caseworker", caseworker_approved: "Caseworker approved: ready for filing",
  filing_acknowledgement_recorded: "Filing acknowledgement recorded", reminders_scheduled: "Deadline reminders scheduled",
  reminder_fired: "Reminder", escalated_to_caseworker: "Escalated to caseworker", resume_failed: "Pipeline could not resume",
};
const VIEWS = [["concern", "Concern"], ["no_concern", "No concern"], ["cannot_tell", "Can't tell from the material"]];
const METHODS = [["video_call", "Video call"], ["in_person", "In person"], ["call_to_registered_number", "Call to the number registered with the platform"]];
const CHANNELS = [["platform_grievance_email", "Platform grievance e-mail"], ["platform_app_or_portal", "Platform app or portal"],
  ["in_person", "In person"], ["post", "Post"], ["other", "Other"]];

const ENUM_LABELS = {
  TG: "Telangana", te: "Telugu", hi: "Hindi", en: "English", ur: "Urdu", none: "None stated",
  fraud: "Fraud (claimed)", threat: "Threat to a customer (claimed)", dont_know: "Doesn't know", not_sure: "Not sure",
  other: "Other",
};

function value(v) {
  if (typeof v === "string" && ENUM_LABELS[v]) return ENUM_LABELS[v];
  if (v === true) return "Yes";
  if (v === false) return "No";
  if (v === null || v === undefined || v === "") return "—";
  if (Array.isArray(v)) return v.join(", ");
  const str = String(v);
  if (/^\d{4}-\d{2}-\d{2}/.test(str)) return fmt(str);
  return str.replace(/_/g, " ");
}
const who = (actor) => (actor.startsWith("caseworker:") ? "caseworker" : actor);

// ---------------------------------------------------------------- shell + routing

export default function CaseworkerApp() {
  const [user, setUser] = useState(undefined);
  const [path, setPath] = useState(window.location.pathname);
  useEffect(() => { auth.current().then(setUser); }, []);
  useEffect(() => {
    const onPop = () => setPath(window.location.pathname);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  const go = (p) => { window.history.pushState(null, "", p); setPath(p); window.scrollTo(0, 0); };
  const m = path.match(/^\/cw\/(c_[0-9a-f]{20})$/);

  let body;
  if (user === undefined) body = <div className="spinner" />;
  else if (!user || !user.groups.includes("caseworker")) body = <SignIn onDone={setUser} denied={user && !user.groups.includes("caseworker")} />;
  else if (m) body = <CaseView id={m[1]} onBack={() => go("/cw")} />;
  else body = <Queue onOpen={(id) => go(`/cw/${id}`)} />;

  return (
    <div className="cw">
      {isPreview && (
        <div className="preview-banner">
          Preview console: no backend connected. The sample case was produced by Hakku's real pipeline and rule engine, run locally on synthetic data.
        </div>
      )}
      <header className="cw-top winter-top">
        <SnowBand />
        <a className="brand" href="/cw" onClick={(e) => { e.preventDefault(); go("/cw"); }}><SnowMark text="Hakku" /> <span>caseworker</span></a>
        {user && (
          <span className="cw-user">{user.email}
            <button className="link" onClick={async () => { await auth.signOut(); setUser(null); }}>Sign out</button>
          </span>
        )}
      </header>
      <main className="cw-main">{body}</main>
      <footer className="foot">Not legal advice. Hakku checks the material provided against published rules; it cannot see the platform's side.</footer>
    </div>
  );
}

function SignIn({ onDone, denied }) {
  const [email, setEmail] = useState("");
  const [pw, setPw] = useState("");
  const [next, setNext] = useState(null);
  const [error, setError] = useState(denied ? "This account is not in the caseworker group." : null);
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = next ? await next(pw) : await auth.signIn(email, pw);
      if (r.newPassword) {
        setNext(() => r.newPassword);
        setPw("");
      } else {
        onDone(await auth.current());
      }
    } catch (err) {
      setError(err.message);
    }
    setBusy(false);
  }

  if (isPreview) {
    return (
      <section className="card narrow">
        <h1>Caseworker console</h1>
        <p>In the deployed app, caseworkers sign in with a union account (Amazon Cognito, caseworker group).</p>
        <button className="primary" onClick={async () => { await auth.signIn(); onDone(await auth.current()); }}>Enter preview console</button>
      </section>
    );
  }
  return (
    <form className="card narrow" onSubmit={submit}>
      <h1>{next ? "Choose a new password" : "Caseworker sign-in"}</h1>
      {!next && <label className="field">E-mail<input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required /></label>}
      <label className="field">{next ? "New password (12+ characters, upper case, number)" : "Password"}
        <input type="password" autoComplete={next ? "new-password" : "current-password"} value={pw} onChange={(e) => setPw(e.target.value)} required />
      </label>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" disabled={busy}>{next ? "Set password" : "Sign in"}</button>
    </form>
  );
}

// ---------------------------------------------------------------- queue

function Queue({ onOpen }) {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);
  const [label, setLabel] = useState("");
  const [made, setMade] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => cwApi.queue().then((d) => setRows(d.cases)).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  async function create(e) {
    e.preventDefault();
    setBusy(true);
    try {
      setMade(await cwApi.createCase(label));
      setLabel("");
      load();
    } catch (err) {
      setError(err.message);
    }
    setBusy(false);
  }

  return (
    <div className="cw-grid">
      <section className="card">
        <h1>Cases</h1>
        <p className="fine">Ordered by the nearest computed deadline.</p>
        {error && <p className="error">{error}</p>}
        {!rows ? <div className="spinner" /> : rows.length === 0 ? <p>No cases yet.</p> : (
          <table className="table">
            <thead><tr><th>Case</th><th>Status</th><th>Next deadline</th><th>Updated</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.case_id} className="clickable" onClick={() => onOpen(r.case_id)}>
                  <td>
                    <a href={`/cw/${r.case_id}`} onClick={(e) => { e.preventDefault(); onOpen(r.case_id); }}>{r.label || r.case_id}</a>
                    {r.synthetic && <span className="tag warn">SYNTHETIC</span>}
                    {r.escalated && <span className="tag bad">Needs attention</span>}
                    <div className="mono fine">{r.case_id}</div>
                  </td>
                  <td>{r.status_label}</td>
                  <td>{r.next_deadline ? <strong>{fmt(r.next_deadline)}</strong> : "—"}</td>
                  <td className="fine">{stamp(r.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {isPreview && <button className="link" onClick={() => { cwApi.resetPreview(); load(); }}>Reset the sample case</button>}
      </section>

      <section className="card">
        <h2>New case</h2>
        <p className="fine">Creates a case and a rider link. Send the link to the rider yourself (SMS or WhatsApp). It is shown once and expires in 3 days.</p>
        <form className="stack" onSubmit={create}>
          <label className="field">Label for your queue (no phone numbers)
            <input value={label} maxLength={80} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Srinu, Kukatpally" />
          </label>
          <button className="secondary" disabled={busy}>Create case and link</button>
        </form>
        {made && (
          <div className="link-box">
            <p><strong>Rider link</strong> (shown once){made.synthetic && <span className="tag warn">SYNTHETIC</span>}</p>
            <code className="mono">{made.rider_link}</code>
            <button className="secondary" onClick={() => navigator.clipboard?.writeText(made.rider_link)}>Copy link</button>
            <p className="fine">Expires {stamp(made.link_expires_at)}.</p>
          </div>
        )}
      </section>
    </div>
  );
}

// ---------------------------------------------------------------- case

function CaseView({ id, onBack, api = cwApi, readOnly = false }) {
  const [d, setD] = useState(null);
  const [error, setError] = useState(null);
  const load = useCallback(() => api.getCase(id).then(setD).catch((e) => setError(e)), [id, api]);
  useEffect(() => { load(); }, [load]);

  if (error) return <section className="card"><p className="error">{error.status === 404 ? "Case not found." : error.message}</p><button className="link" onClick={onBack}>← Cases</button></section>;
  if (!d) return <div className="spinner" />;
  const c = d.case;
  const result = d.rules?.result;
  const evidenceIds = new Set((d.evidence || []).map((e) => e.evidenceId));

  return (
    <div className="case">
      {onBack && <button className="link back" onClick={onBack}>← Cases</button>}
      <header className="case-head card">
        <div>
          <h1>{c.label || c.caseId}</h1>
          <div className="mono fine">{c.caseId}</div>
        </div>
        <div className="case-status">
          {c.synthetic && <span className="tag warn">SYNTHETIC CASE: dramatised</span>}
          <span className={"status-pill s-" + c.status}>{d.status_label}</span>
        </div>
      </header>
      {c.escalated && <p className="error">The pipeline stopped ({c.escalationReason}). The case is held here for you; nothing was filed.</p>}

      <div className="cw-grid">
        <div className="col">
          <Evidence d={d} />
          <Facts d={d} evidenceIds={evidenceIds} />
        </div>
        <div className="col">
          {result ? <RuleResult result={result} sha={d.rules.sha256} filing={d.filing} /> : (
            <section className="card"><h2>Rule check</h2><p className="fine">Runs after the rider confirms the facts.</p></section>
          )}
        </div>
      </div>

      {result && <Packet d={d} />}
      {!readOnly && c.status === "waiting_for_caseworker_review" && result && <Review d={d} onDone={load} />}
      {d.review && <ReviewRecord review={d.review} result={result} />}
      {!readOnly && c.status === "ready_for_filing" && <Filing d={d} onDone={load} />}
      {d.filing && <FilingRecord filing={d.filing} />}
      <Events d={d} />
    </div>
  );
}

function Evidence({ d }) {
  return (
    <section className="card">
      <h2>Evidence</h2>
      {(d.evidence || []).length === 0 ? <p className="fine">No files yet.</p> : (
        <ul className="ev-list">
          {d.evidence.map((e) => (
            <li key={e.evidenceId} className={"ev " + e.state}>
              {e.view_url && e.contentType?.startsWith("image/") ? (
                <a href={e.view_url} target="_blank" rel="noreferrer"><img src={e.view_url} alt={e.type} /></a>
              ) : <span className="ev-icon" aria-hidden="true">{e.contentType?.startsWith("audio/") ? "🎙️" : "📄"}</span>}
              <div>
                <strong>{value(e.type)}</strong> <span className="mono fine">{e.evidenceId}</span>
                <div className="fine">
                  {e.state === "sealed" ? <>Locked ({e.lockMode}) until {stamp(e.retainUntil)}</> : e.state}
                  {e.duplicateOf && <> · duplicate of {e.duplicateOf}</>}
                  {e.matchesDeviceHash === false && <span className="tag bad">hash differs from rider's phone</span>}
                  {e.matchesDeviceHash === true && <> · matches rider's phone</>}
                  {e.rejectReason && <> · {e.rejectReason}</>}
                </div>
                {e.sha256 && <div className="mono hash">SHA-256 {e.sha256}</div>}
              </div>
            </li>
          ))}
        </ul>
      )}
      {(d.transcripts || []).map((t) => (
        <div key={t.evidenceId} className="transcript">
          <h3>Voice note ({t.locale}){t.lowConfidence && <span className="tag warn">low confidence</span>}</h3>
          <p>{t.text}</p>
          {t.note && <p className="fine">{t.note}</p>}
        </div>
      ))}
      {(d.extractions || []).some((x) => x.status !== "ok") && (
        <p className="fine">Some files could not be read automatically; the rider typed those facts.</p>
      )}
    </section>
  );
}

function Facts({ d }) {
  const facts = Object.entries(d.facts || {}).sort(([a], [b]) => Object.keys(FACT_LABELS).indexOf(a) - Object.keys(FACT_LABELS).indexOf(b));
  if (!facts.length) return null;
  return (
    <section className="card">
      <h2>Facts</h2>
      <p className="fine">Only rider-confirmed facts reach the rule engine. Suggestions from reading the files are shown where the rider changed them.</p>
      <table className="table facts">
        <tbody>
          {facts.map(([name, f]) => (
            <tr key={name}>
              <th>{FACT_LABELS[name] || name}</th>
              <td>
                {name === "reason_text" && f.value ? <q>{f.value}</q> : value(f.value)}
                {f.changedFromProposal && <div className="fine">Rider changed this from “{value(f.proposedValue)}”</div>}
              </td>
              <td className="fine">{SOURCE_LABELS[f.sourceEvidenceId] || <span className="mono">{f.sourceEvidenceId}</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function Verify({ on, note }) {
  return on ? <span className="tag verify" title={note || "Check this citation against the published Rules before relying on it."}>check citation</span> : null;
}

function RuleResult({ result, sha, filing }) {
  return (
    <section className="card">
      <h2>Rule check <span className="fine">rule pack {result.rule_pack?.version || result.rule_pack}</span></h2>
      <p className="fine">{result.disclaimer}</p>
      <h3>Does the Act apply?</h3>
      <ul className="results">
        {result.gates.map((g) => (
          <li key={g.id}><span className={"res r-" + g.result}>{g.result_text}</span> {g.label} <span className="cite">{g.citation}</span><Verify on={g.verify} note={g.verify_note} />
            {g.detail && <div className="fine">{g.detail}</div>}</li>
        ))}
      </ul>
      {result.applies && (
        <>
          <h3>Checked against the material provided</h3>
          <ul className="results">
            {result.checks.map((ch) => (
              <li key={ch.id}>
                <span className={"res r-" + ch.result}>{ch.result_text}</span> {ch.label} <span className="cite">{ch.citation}</span>
                <Verify on={ch.verify} note={ch.verify_note} />
                {ch.detail && <div className="fine">{ch.detail}</div>}
                {ch.override && <div className="fine">Caseworker override (engine said “{ch.engine_result}”): {ch.override.note}</div>}
              </li>
            ))}
          </ul>
          {result.claimed_exception && (
            <p className="note">Platform's <strong>claimed</strong> ground: {result.claimed_exception.exception}. {result.claimed_exception.text}</p>
          )}
          <h3>Deadlines</h3>
          <table className="table deadlines">
            <tbody>
              {result.deadlines.map((dl) => (
                <tr key={dl.id}>
                  <th>{dl.label}<div className="cite">{dl.amount} {dl.unit.replace("_", " ")} · {dl.citation} <Verify on={dl.verify} note={dl.verify_note} /></div></th>
                  <td>
                    {dl.status === "computed" ? <strong>{fmt(dl.due)}</strong> : <span className="fine">{dl.text}</span>}
                    {filing && dl.id === "idrc_filing" && <span className="tag ok">filed {fmt(filing.filedAt)}</span>}
                    {dl.anchor_date && <div className="fine">from {fmt(dl.anchor_date)}</div>}
                    {dl.text && dl.status === "computed" && <div className="fine">{dl.text}</div>}
                    {dl.calendar_note && <div className="fine warn-text">{dl.calendar_note}</div>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {result.filing_target && <p className="note">{result.filing_target.label}</p>}
          {(result.info_routes || []).length > 0 && (
            <details><summary>Other routes (information only)</summary>
              <ul>{result.info_routes.map((r) => <li key={r.id}>{r.label} ({r.citation}): {r.note}</li>)}</ul>
            </details>
          )}
        </>
      )}
      <p className="mono hash">Result SHA-256 {sha}</p>
    </section>
  );
}

function Packet({ d }) {
  const en = d.drafts?.en;
  const others = Object.values(d.drafts || {}).filter((x) => x.language !== "en");
  return (
    <section className="card">
      <h2>Complaint packet</h2>
      <p className="fine">The English text comes from a fixed template filled with confirmed facts and the rule result. A model only translates it, and a translation that changes any date, number or provision is rejected.</p>
      {en && <>
        <h3>English <span className={"tag " + (en.status === "verified" ? "ok" : "warn")}>{en.status}</span>
          {en.source === "caseworker_edit" && <span className="tag">edited by caseworker</span>}</h3>
        <pre className="packet">{en.text}</pre>
      </>}
      {others.map((x) => (
        <div key={x.language}>
          <h3>{x.language === "te" ? "Telugu" : x.language === "hi" ? "Hindi" : x.language} translation
            <span className={"tag " + (x.status === "verified" ? "ok" : "warn")}>{x.status.replace(/_/g, " ")}</span></h3>
          {x.status === "failed" && <p className="fine">Translation unavailable ({x.error}). The English packet stands.</p>}
          {x.status === "rejected" && <p className="fine">Rejected by the verifier: {(x.verifier?.problems || []).join("; ")}. The English packet stands.</p>}
          {x.status === "stale_after_edit" && <p className="fine">The English text was edited after this translation; use the English packet.</p>}
          {x.status === "verified" && <pre className="packet" lang={x.language}>{x.text}</pre>}
        </div>
      ))}
    </section>
  );
}

function Review({ d, onDone }) {
  const result = d.rules.result;
  const [views, setViews] = useState({});
  const [notes, setNotes] = useState({});
  const [overrides, setOverrides] = useState({});
  const [edited, setEdited] = useState(d.drafts?.en?.text || "");
  const [method, setMethod] = useState("");
  const [identity, setIdentity] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const items = result.judgment_items;
  const ready = identity && method && items.every((j) => views[j.id]) && !busy;
  const overridable = result.checks.filter((c) => c.overridable);

  async function approve() {
    setBusy(true);
    setError(null);
    const body = {
      identity_verified: identity, identity_method: method,
      judgments: Object.fromEntries(items.map((j) => [j.id, { view: views[j.id], note: notes[j.id] || "" }])),
      overrides: Object.fromEntries(Object.entries(overrides).filter(([, o]) => o.result)),
    };
    if (edited.trim() !== (d.drafts?.en?.text || "").trim()) body.edited_text_en = edited;
    try {
      await cwApi.approve(d.case.caseId, body);
      onDone();
    } catch (e) {
      setError(e instanceof CwError ? e.message : String(e));
    }
    setBusy(false);
  }

  return (
    <section className="card review">
      <h2>Your review</h2>
      <p className="fine">These are your judgments. Hakku does not answer them.</p>
      {items.map((j) => (
        <fieldset key={j.id} className="judgment">
          <legend>{j.label} <span className="cite">{j.citation}</span><Verify on={j.verify} /></legend>
          {j.reason_text && <p><q>{j.reason_text}</q></p>}
          <div className="radios">
            {VIEWS.map(([v, l]) => (
              <label key={v}><input type="radio" name={j.id} checked={views[j.id] === v} onChange={() => setViews({ ...views, [j.id]: v })} /> {l}</label>
            ))}
          </div>
          <input className="note-in" placeholder="Note (optional)" maxLength={600} value={notes[j.id] || ""}
            onChange={(e) => setNotes({ ...notes, [j.id]: e.target.value })} />
        </fieldset>
      ))}

      {overridable.length > 0 && (
        <details>
          <summary>Override a check (with a reason)</summary>
          {overridable.map((ch) => (
            <div key={ch.id} className="override">
              <p>{ch.label}: engine says <strong>{ch.result_text}</strong></p>
              <select value={overrides[ch.id]?.result || ""} onChange={(e) => setOverrides({ ...overrides, [ch.id]: { ...overrides[ch.id], result: e.target.value } })}>
                <option value="">Keep the engine's result</option>
                <option value="found">Found in the material provided</option>
                <option value="not_found_in_material">Not found in the material provided</option>
              </select>
              <input className="note-in" placeholder="Why (required)" maxLength={600} value={overrides[ch.id]?.note || ""}
                onChange={(e) => setOverrides({ ...overrides, [ch.id]: { ...overrides[ch.id], note: e.target.value } })} />
            </div>
          ))}
        </details>
      )}

      <details>
        <summary>Edit the English packet</summary>
        {isPreview ? <p className="fine">Edits are checked by the server's verifier, so editing is off in the preview.</p> : (
          <>
            <p className="fine">Your edit is checked again: every date, time and provision must still match the confirmed facts and the rule result.</p>
            <textarea className="packet-edit" rows={18} value={edited} onChange={(e) => setEdited(e.target.value)} />
            <button className="link" onClick={() => setEdited(d.drafts?.en?.text || "")}>Reset to the template text</button>
          </>
        )}
      </details>

      <fieldset className="identity">
        <legend>Rider identity</legend>
        <select value={method} onChange={(e) => setMethod(e.target.value)} aria-label="How you verified the rider">
          <option value="">How did you verify the rider?</option>
          {METHODS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <label className="check"><input type="checkbox" checked={identity} onChange={(e) => setIdentity(e.target.checked)} />
          I have verified that the person who sent this evidence is the rider named in the packet.</label>
        {d.case.synthetic && <p className="fine">Synthetic case: the identity check is simulated.</p>}
      </fieldset>

      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" disabled={!ready} onClick={approve}>Approve: mark ready for filing</button>
      <p className="fine">Approval does not file anything. You file the packet through the platform's grievance channel, then record the acknowledgement here.</p>
    </section>
  );
}

function ReviewRecord({ review, result }) {
  const labels = Object.fromEntries((result?.judgment_items || []).map((j) => [j.id, j.label]));
  return (
    <section className="card">
      <h2>Review recorded</h2>
      <p className="fine">{stamp(review.at)} · identity verified by {value(review.identityMethod)}</p>
      <ul className="results">
        {Object.entries(review.judgments || {}).map(([id, j]) => (
          <li key={id}><span className={"res v-" + j.view}>{VIEWS.find(([v]) => v === j.view)?.[1]}</span> {labels[id] || id}
            {j.note && <div className="fine">{j.note}</div>}</li>
        ))}
      </ul>
    </section>
  );
}

function Filing({ d, onDone }) {
  const ex = d.preview?.filed_example;
  const [f, setF] = useState(ex ? { ...ex } : { reference: "", channel: "", filed_at: "", received_at: "", filed_to: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });

  async function save(e) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await cwApi.filed(d.case.caseId, f);
      onDone();
    } catch (err) {
      setError(err.message);
    }
    setBusy(false);
  }
  return (
    <form className="card review" onSubmit={save}>
      <h2>Record the filing acknowledgement</h2>
      <p className="fine">Hakku does not file. After you file the packet, record the acknowledgement you received. The case is marked filed only with an acknowledgement reference and its date.</p>
      {ex && <p className="fine">Preview: filled with the sample filing the deadlines were computed for.</p>}
      <div className="form-grid">
        <label className="field">Acknowledgement reference<input value={f.reference} maxLength={120} onChange={set("reference")} required /></label>
        <label className="field">Filed through
          <select value={f.channel} onChange={set("channel")} required>
            <option value="">Choose</option>
            {CHANNELS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>
        <label className="field">Filed at (IST)<input type="datetime-local" value={f.filed_at} onChange={set("filed_at")} required /></label>
        <label className="field">Acknowledgement received (IST)<input type="datetime-local" value={f.received_at} onChange={set("received_at")} required /></label>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" disabled={busy}>Record acknowledgement</button>
    </form>
  );
}

function FilingRecord({ filing }) {
  return (
    <section className="card">
      <h2>Filed (acknowledgement recorded)</h2>
      <p>Reference <strong className="mono">{filing.reference}</strong> · {value(filing.channel)} · filed {fmt(filing.filedAt)} · acknowledged {fmt(filing.receivedAt)}</p>
      <p className="fine">Post-filing deadlines above are counted from the filing date. Reminders are scheduled for each one.</p>
    </section>
  );
}

function Events({ d }) {
  const ev = d.events || [];
  if (!ev.length) return null;
  const reminders = ev.filter((e) => e.action === "reminder_fired");
  return (
    <section className="card">
      <h2>Case history
        {d.chain && <span className={"tag " + (d.chain.ok ? "ok" : "bad")}>{d.chain.ok ? `hash chain intact · ${d.chain.count} events` : `chain broken at event ${d.chain.broken_at}`}</span>}
      </h2>
      {reminders.length > 0 && <p className="note">Latest reminder: {reminders.at(-1).data.label}, due {fmt(reminders.at(-1).data.due)}</p>}
      <details>
        <summary>All {ev.length} events</summary>
        <ol className="events">
          {ev.map((e) => (
            <li key={e.seq}>
              <span className="fine">{stamp(e.ts)}</span> <strong>{ACTIONS[e.action] || e.action}</strong> <span className="fine">by {who(e.actor)}</span>
              <div className="mono hash">{e.hash.slice(0, 16)}… ← {(e.prev_hash || "genesis").slice(0, 16)}</div>
            </li>
          ))}
        </ol>
      </details>
    </section>
  );
}

// ---------------------------------------------------------------- replay (judges, no login)

const STAGES = [["review", "1. Rider confirmed the facts"], ["ready", "2. Caseworker approved"],
  ["filed", "3. Acknowledgement recorded"]];

export function ReplayApp() {
  const [stage, setStage] = useState("review");
  const api = useMemo(() => ({
    getCase: async () => {
      const f = (await import("../lib/fixtures/caseworker.json")).default;
      return { ...f[stage], preview: { fixture: true } };
    },
  }), [stage]);
  return (
    <div className="cw">
      <div className="preview-banner">
        Replay of a SYNTHETIC CASE (dramatised). Every value below was produced by Hakku's own pipeline
        code and rule engine; the evidence-reading model was replaced by a fixed reading, and no translation model was used.
      </div>
      <header className="cw-top winter-top">
        <SnowBand />
        <span className="brand"><SnowMark text="Hakku" /> <span>replay</span></span>
        <a href="/" className="link">About</a>
      </header>
      <main className="cw-main">
        <div className="stages" role="tablist">
          {STAGES.map(([k, l]) => (
            <button key={k} role="tab" aria-selected={stage === k} className={"chip" + (stage === k ? " on" : "")}
              onClick={() => setStage(k)}>{l}</button>
          ))}
        </div>
        <CaseView key={stage} id="replay" api={api} readOnly />
      </main>
      <footer className="foot">Not legal advice. Hakku checks the material provided against published rules; it cannot see the platform's side.</footer>
    </div>
  );
}
