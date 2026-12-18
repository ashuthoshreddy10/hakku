import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api.js";
import { baseType, checkFile, sha256Hex } from "../lib/hash.js";
import { LANGS, LANG_NAMES, READ_LANGS } from "../lib/i18n.js";

// ---------------------------------------------------------------- language

export function LanguageScreen({ onPick, t }) {
  return (
    <section className="screen">
      <p className="tagline">{t("tagline")}</p>
      <h1 className="center">{t("chooseLanguage")}</h1>
      <div className="stack">
        {LANGS.map((l) => (
          <button key={l} className="big-choice" lang={l} onClick={() => onPick(l)}>
            {LANG_NAMES[l]}
          </button>
        ))}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------- consent

export function ConsentScreen({ t, lang, data, link, onDone }) {
  const [reads, setReads] = useState(lang === "en" ? ["en"] : [lang]);
  const [agree, setAgree] = useState(false);
  const [authorise, setAuthorise] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const c = data.consent;
  const toggle = (l) => setReads((r) => (r.includes(l) ? r.filter((x) => x !== l) : [...r, l]));
  const ready = agree && authorise && reads.length > 0 && !busy;

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      onDone(await api.consent(link.id, link.token, {
        consent: true, union_authorisation: true, consent_version: c.version,
        language: lang, rider_languages: reads,
      }));
    } catch (e) {
      setError(e.status === 0 ? t("network") : e.message);
      setBusy(false);
    }
  }

  return (
    <section className="screen">
      <Step n={1} t={t} />
      <h1>{t("consentTitle")}</h1>

      <h2>{t("readLanguages")}</h2>
      <div className="chips">
        {READ_LANGS.map((l) => (
          <button key={l} className={"chip" + (reads.includes(l) ? " on" : "")} lang={l}
            aria-pressed={reads.includes(l)} onClick={() => toggle(l)}>
            {LANG_NAMES[l]}
          </button>
        ))}
      </div>

      {lang !== "en" && <p className="note">{t("consentEnglishNote")}</p>}
      <ConsentBlock text={c.consent} checked={agree} onChange={setAgree} label={t("iAgree")} />
      <ConsentBlock text={c.union_authorisation} checked={authorise} onChange={setAuthorise} label={t("iAuthorise")} />
      <p className="fine" lang="en">{c.not_legal_advice}</p>

      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" disabled={!ready} onClick={submit}>{t("continue")}</button>
    </section>
  );
}

function ConsentBlock({ text, checked, onChange, label }) {
  return (
    <label className={"consent" + (checked ? " on" : "")}>
      <span className="consent-text" lang="en">{text}</span>
      <span className="consent-check">
        <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
        <span>{label}</span>
      </span>
    </label>
  );
}

// ---------------------------------------------------------------- questions

const QUESTIONS = [
  ["work_state", [["TG", "a_TG"], ["other", "a_other_state"]]],
  ["platform", [["zomato", "Zomato"], ["swiggy", "Swiggy"], ["zepto", "Zepto"], ["blinkit", "Blinkit"],
    ["uber", "Uber"], ["ola", "Ola"], ["rapido", "Rapido"], ["other", "a_other"]]],
  ["action_type", [["full_block", "a_full_block"], ["temporary_suspension", "a_temporary_suspension"],
    ["fewer_orders", "a_fewer_orders"], ["payouts_held", "a_payouts_held"], ["not_sure", "a_not_sure"]]],
  ["earlier_warning_reported", [["yes", "a_yes"], ["no", "a_no"], ["not_sure", "a_not_sure"]]],
  ["registration_status", [["registered", "a_registered"], ["not_registered", "a_not_registered"],
    ["dont_know", "a_dont_know"]]],
];

export function QuestionsScreen({ t, data, link, onDone }) {
  const [answers, setAnswers] = useState(data.answers || {});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const complete = QUESTIONS.every(([q]) => answers[q]);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      onDone(await api.answers(link.id, link.token, answers));
    } catch (e) {
      setError(e.status === 0 ? t("network") : e.message);
      setBusy(false);
    }
  }

  return (
    <section className="screen">
      <Step n={2} t={t} />
      <h1>{t("questionsTitle")}</h1>
      {QUESTIONS.map(([q, opts]) => (
        <fieldset key={q} className="question">
          <legend>{t("q_" + q)}</legend>
          <div className="chips">
            {opts.map(([value, label]) => (
              <button key={value} className={"chip" + (answers[q] === value ? " on" : "")}
                aria-pressed={answers[q] === value}
                onClick={() => setAnswers((a) => ({ ...a, [q]: value }))}>
                {label.startsWith("a_") ? t(label) : label}
              </button>
            ))}
          </div>
          {q === "earlier_warning_reported" && answers[q] === "yes" && <p className="note">{t("earlierHint")}</p>}
        </fieldset>
      ))}
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" disabled={!complete || busy} onClick={save}>{t("continue")}</button>
    </section>
  );
}

// ---------------------------------------------------------------- upload

const SCREENSHOT_TYPES = ["block_notice", "earlier_notice", "reasons", "final_decision", "earnings", "rating", "chat", "other"];
const ICONS = { block_notice: "⛔", earlier_notice: "⚠️", reasons: "📝", final_decision: "⚖️", earnings: "₹",
  rating: "★", chat: "💬", voice_note: "🎙️", other: "📎" };

export function UploadScreen({ t, data, link, onChange, onEditAnswers }) {
  const [local, setLocal] = useState([]); // uploads not yet known to the server
  const [pickType, setPickType] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const fileInput = useRef(null);

  const server = data.evidence || [];
  const pending = server.some((e) => e.state === "pending_upload") || local.some((u) => u.phase === "uploading");
  const usable = server.filter((e) => e.state === "sealed" && !e.duplicate_of).length;

  // Poll while the server is still checking files.
  useEffect(() => {
    if (!server.some((e) => e.state === "pending_upload")) return;
    const id = setTimeout(() => api.getCase(link.id, link.token).then(onChange).catch(() => {}), 1500);
    return () => clearTimeout(id);
  }, [data]); // eslint-disable-line react-hooks/exhaustive-deps

  function choose(type) {
    setError(null);
    setPickType(type);
    fileInput.current.value = "";
    fileInput.current.click();
  }

  async function send(type, file) {
    const problem = checkFile(type, file);
    if (problem) {
      setError(t(problem));
      return;
    }
    const localId = crypto.randomUUID();
    setLocal((l) => [...l, { localId, type, phase: "uploading" }]);
    try {
      const sha256 = await sha256Hex(file);
      const req = await api.requestUpload(link.id, link.token, {
        type, content_type: baseType(file.type), size_bytes: file.size, sha256,
      });
      await api.uploadToS3(req.upload, file);
      setLocal((l) => l.filter((u) => u.localId !== localId));
      onChange(await api.getCase(link.id, link.token));
    } catch (e) {
      setLocal((l) => l.map((u) => (u.localId === localId ? { ...u, phase: "failed" } : u)));
      if (e.status && e.status !== 0) setError(e.message);
    }
  }

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      onChange(await api.submit(link.id, link.token));
    } catch (e) {
      setError(e.status === 0 ? t("network") : e.message);
      setBusy(false);
    }
  }

  return (
    <section className="screen">
      <Step n={3} t={t} />
      <h1>{t("uploadTitle")}</h1>
      <p className="lead">{t("uploadIntro")}</p>
      {data.answers?.earlier_warning_reported === "yes" && <p className="note">{t("earlierHint")}</p>}

      <div className="type-grid">
        {SCREENSHOT_TYPES.map((type) => (
          <button key={type} className={"type" + (type === "block_notice" ? " first" : "")} onClick={() => choose(type)}>
            <span className="icon" aria-hidden="true">{ICONS[type]}</span>
            <span>{t("t_" + type)}</span>
          </button>
        ))}
      </div>
      <input ref={fileInput} type="file" hidden accept="image/jpeg,image/png,image/webp,application/pdf"
        onChange={(e) => e.target.files[0] && send(pickType, e.target.files[0])} />

      <Recorder t={t} onFile={(f) => send("voice_note", f)} />

      {error && <p className="error" role="alert">{error}</p>}

      {(server.length > 0 || local.length > 0) && (
        <>
          <h2>{t("yourFiles")}</h2>
          <ul className="files">
            {server.map((e) => <EvidenceRow key={e.evidence_id} t={t} e={e} />)}
            {local.map((u) => (
              <li key={u.localId} className={"file " + u.phase}>
                <span className="icon" aria-hidden="true">{ICONS[u.type]}</span>
                <span className="file-name">{t("t_" + u.type)}</span>
                <span className="state">{t(u.phase === "failed" ? "s_failed" : "s_uploading")}</span>
              </li>
            ))}
          </ul>
        </>
      )}

      <div className="submit-area">
        <p className="fine">{usable < 1 ? t("needOne") : pending ? t("waitChecking") : t("submitHint")}</p>
        <button className="primary" disabled={usable < 1 || pending || busy} onClick={submit}>{t("submit")}</button>
        <button className="link" onClick={onEditAnswers}>{t("back")}</button>
      </div>
    </section>
  );
}

function EvidenceRow({ t, e }) {
  let state = "s_checking";
  let cls = "checking";
  if (e.state === "sealed" && e.duplicate_of) [state, cls] = ["s_duplicate", "duplicate"];
  else if (e.state === "sealed") [state, cls] = ["s_sealed", "sealed"];
  else if (e.state === "rejected") [state, cls] = ["s_rejected", "rejected"];
  return (
    <li className={"file " + cls}>
      <span className="icon" aria-hidden="true">{ICONS[e.type]}</span>
      <span className="file-name">{t("t_" + e.type)}</span>
      <span className="state">{t(state)}</span>
      {e.sha256 && cls === "sealed" && (
        <span className="hash" title={e.sha256}>{t("fingerprint")}: <code>{e.sha256.slice(0, 12)}…</code></span>
      )}
      {e.reject_reason && <span className="hash" title={e.reject_reason}>{t("rejectedHint")}</span>}
    </li>
  );
}

// ---------------------------------------------------------------- voice note

const MAX_SECONDS = 120;

function Recorder({ t, onFile }) {
  const [phase, setPhase] = useState("idle"); // idle | recording | review | blocked
  const [seconds, setSeconds] = useState(0);
  const [clip, setClip] = useState(null);
  const rec = useRef(null);
  const timer = useRef(null);

  useEffect(() => () => {
    clearInterval(timer.current);
    if (clip) URL.revokeObjectURL(clip.url);
  }, [clip]);

  async function start() {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setPhase("blocked");
      return;
    }
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      setPhase("blocked");
      return;
    }
    const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"].find((m) => MediaRecorder.isTypeSupported(m)) || "";
    const r = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    const chunks = [];
    r.ondataavailable = (ev) => ev.data.size && chunks.push(ev.data);
    r.onstop = () => {
      stream.getTracks().forEach((tr) => tr.stop());
      clearInterval(timer.current);
      const type = baseType(r.mimeType || mime || "audio/webm");
      const blob = new Blob(chunks, { type });
      const ext = { "audio/webm": "webm", "audio/mp4": "m4a", "audio/ogg": "ogg" }[type] || "webm";
      setClip({ file: new File([blob], `voice-note.${ext}`, { type }), url: URL.createObjectURL(blob) });
      setPhase("review");
    };
    rec.current = r;
    r.start();
    setSeconds(0);
    setPhase("recording");
    timer.current = setInterval(() => setSeconds((s) => {
      if (s + 1 >= MAX_SECONDS) r.state === "recording" && r.stop();
      return s + 1;
    }), 1000);
  }

  const stop = () => rec.current?.state === "recording" && rec.current.stop();
  const mmss = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

  return (
    <div className="recorder">
      <div className="recorder-head">
        <span className="icon" aria-hidden="true">{ICONS.voice_note}</span>
        <div>
          <strong>{t("t_voice_note")}</strong>
          <p className="fine">{t("voiceHint")}</p>
        </div>
      </div>
      {phase === "idle" && <button className="secondary" onClick={start}>● {t("record")}</button>}
      {phase === "recording" && (
        <button className="secondary recording" onClick={stop}>■ {t("stop")} <span className="timer">{mmss}</span></button>
      )}
      {phase === "review" && clip && (
        <div className="stack">
          <audio controls src={clip.url} />
          <button className="secondary" onClick={() => { onFile(clip.file); setClip(null); setPhase("idle"); }}>
            {t("useRecording")}
          </button>
          <button className="link" onClick={() => { setClip(null); setPhase("idle"); }}>{t("recordAgain")}</button>
        </div>
      )}
      {phase === "blocked" && <p className="note">{t("micBlocked")}</p>}
    </div>
  );
}

// ---------------------------------------------------------------- confirm facts

// What the rider confirms. Order matters: it follows the story. Only these reach the rule
// engine, and only after the rider presses confirm.
const FACTS = [
  ["notice_present", "bool", true],
  ["notice_datetime", "datetime", false, "notice"],
  ["effective_datetime", "datetime", false],
  ["reason_text", "text", false, "notice"],
  ["claimed_exception", "enum", true, null, [["none", "e_none"], ["fraud", "e_fraud"], ["threat", "e_threat"], ["other", "e_other"]]],
  ["notice_language", "enum", false, "notice", [["te", "తెలుగు"], ["hi", "हिन्दी"], ["en", "English"], ["ur", "اردو"], ["other", "a_other"]]],
  ["reasons_datetime", "datetime", false, "notice"],
  ["earlier_notice_datetime", "datetime", false, "earlier"],
  ["final_decision_present", "bool", true],
];
const CONFLICTS = { platform: QUESTIONS[1][1], action_type: QUESTIONS[2][1] };

function initialValues(data) {
  const props = Object.fromEntries((data.confirm?.proposals || []).map((p) => [p.name, p]));
  const v = {};
  for (const [name, kind] of FACTS) v[name] = props[name] ? props[name].value : kind === "bool" ? null : null;
  for (const name of Object.keys(CONFLICTS)) if (props[name]) v[name] = props[name].value;
  return { values: v, props };
}

export function ConfirmScreen({ t, data, link, onDone }) {
  const [{ values: start, props }] = useState(() => initialValues(data));
  const [values, setValues] = useState(start);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const c = data.confirm || {};
  const set = (name, v) => setValues((x) => ({ ...x, [name]: v }));
  const show = (cond) => !cond || (cond === "notice" ? values.notice_present === true
    : data.answers?.earlier_warning_reported !== "no" || props.earlier_notice_datetime);
  const visible = FACTS.filter(([, , , cond]) => show(cond));
  const missing = visible.filter(([n, , req]) => req && (values[n] === null || values[n] === undefined));

  async function confirm() {
    setBusy(true);
    setError(null);
    const facts = {};
    for (const [name] of FACTS) {
      const shown = visible.some(([n]) => n === name);
      const value = shown ? values[name] ?? null : null;
      facts[name] = { value: value === "" ? null : value, source_evidence_id: props[name]?.source_evidence_id ?? null };
    }
    for (const name of Object.keys(CONFLICTS)) {
      if (props[name]) facts[name] = { value: values[name], source_evidence_id: props[name].source_evidence_id ?? null };
    }
    try {
      onDone(await api.confirm(link.id, link.token, { facts }));
    } catch (e) {
      setError(e.status === 0 ? t("network") : e.message);
      setBusy(false);
    }
  }

  return (
    <section className="screen">
      <Step n={4} t={t} />
      <h1>{t("confirmTitle")}</h1>
      <p className="lead">{(c.proposals || []).length ? t("confirmIntro") : t("noProposals")}</p>
      {data.preview && <p className="fine" lang="en">Preview: these suggestions are fixed examples, not read from your files.</p>}

      {Object.keys(c.evidence_urls || {}).length > 0 && (
        <div className="thumbs" aria-label={t("yourFiles")}>
          {Object.entries(c.evidence_urls).map(([id, url]) => (
            <a key={id} href={url} target="_blank" rel="noreferrer">
              <img src={url} alt={t("foundInFile")} onError={(e) => { e.currentTarget.parentElement.hidden = true; }} />
            </a>
          ))}
        </div>
      )}

      {c.transcript && (
        <div className="transcript">
          <h2>{t("yourVoiceNote")}</h2>
          <p>{c.transcript.text}</p>
          {c.transcript.low_confidence && <p className="warn-note">{t("transcriptLow")}</p>}
        </div>
      )}

      {Object.entries(CONFLICTS).map(([name, options]) => props[name] && (
        <FactCard key={name} t={t} label={t("f_" + name)} prop={props[name]} urls={c.evidence_urls} required>
          <Choices t={t} options={options} value={values[name]} onChange={(v) => set(name, v)} />
        </FactCard>
      ))}

      {visible.map(([name, kind, req, , options]) => (
        <FactCard key={name} t={t} label={t("f_" + name)} prop={props[name]} urls={c.evidence_urls}
          required={req} missing={req && (values[name] === null || values[name] === undefined)}>
          {kind === "bool" && <Choices t={t} options={[[true, "a_yes"], [false, "a_no"]]} value={values[name]}
            onChange={(v) => set(name, v)} />}
          {kind === "enum" && <Choices t={t} options={options} value={values[name]} onChange={(v) => set(name, v)}
            allowNone={!req} />}
          {kind === "datetime" && <DateTimeField t={t} value={values[name]} onChange={(v) => set(name, v)} />}
          {kind === "text" && (
            <textarea className="text-in" rows={3} maxLength={500} value={values[name] || ""}
              placeholder={t("reasonPlaceholder")} onChange={(e) => set(name, e.target.value || null)} />
          )}
        </FactCard>
      ))}

      {error && <p className="error" role="alert">{error}</p>}
      <div className="submit-area">
        <button className="primary" disabled={busy || missing.length > 0} onClick={confirm}>{t("confirmButton")}</button>
        <p className="fine center">{t("confirmHint")}</p>
      </div>
    </section>
  );
}

function FactCard({ t, label, prop, urls, required, missing, children }) {
  // Show the screenshot beside a fact only when the fact quotes it; all files are shown once above.
  const img = prop?.quote && prop.source_evidence_id && urls?.[prop.source_evidence_id];
  const low = prop && prop.confidence === "low";
  return (
    <fieldset className={"fact" + (low ? " low" : "") + (missing ? " missing" : "")}>
      <legend>{label}{required && <span className="req" title={t("required")}> *</span>}</legend>
      {(img || prop?.quote) && (
        <div className="source">
          {img && <a href={img} target="_blank" rel="noreferrer"><img src={img} alt={t("foundInFile")} /></a>}
          {prop?.quote && <q lang="und">{prop.quote}</q>}
        </div>
      )}
      {low && <p className="warn-note">{t("checkCarefully")}</p>}
      {children}
    </fieldset>
  );
}

function Choices({ t, options, value, onChange, allowNone }) {
  const opts = allowNone ? [...options, [null, "notKnown"]] : options;
  return (
    <div className="chips">
      {opts.map(([v, label]) => (
        <button key={String(v)} type="button" className={"chip" + (value === v ? " on" : "")} aria-pressed={value === v}
          onClick={() => onChange(v)}>
          {label.startsWith("a_") || label.startsWith("e_") || label === "notKnown" ? t(label) : label}
        </button>
      ))}
    </div>
  );
}

function DateTimeField({ t, value, onChange }) {
  const [d, tm] = (value || "").split("T");
  const emit = (date, time) => onChange(date ? (time ? `${date}T${time}` : date) : null);
  return (
    <div className="dt">
      <label>{t("dateLabel")}<input type="date" value={d || ""} min="2024-01-01" max="2028-12-31"
        onChange={(e) => emit(e.target.value, tm)} /></label>
      <label>{t("timeLabel")}<input type="time" value={tm || ""} disabled={!d}
        onChange={(e) => emit(d, e.target.value)} /></label>
      {value && <button type="button" className="link" onClick={() => onChange(null)}>{t("notKnown")}</button>}
    </div>
  );
}

// ---------------------------------------------------------------- after submit

export function SentScreen({ t, data, onPoll }) {
  const waiting = data.status === "processing" || (data.status === "waiting_for_rider_confirmation" && !data.facts_confirmed);
  useEffect(() => {
    if (!waiting || !onPoll) return undefined;
    const id = setInterval(onPoll, 5000);
    return () => clearInterval(id);
  }, [waiting, onPoll]);
  const confirmed = data.facts_confirmed || !["processing", "waiting_for_rider_confirmation"].includes(data.status);
  return (
    <section className="screen">
      <Step n={4} t={t} />
      <div className="done-mark" aria-hidden="true">✓</div>
      <h1 className="center">{t(confirmed ? "confirmedTitle" : "sentTitle")}</h1>
      <p className="lead center">{t(confirmed ? "confirmedBody" : "sentBody")}</p>
      <dl className="status">
        <dt>{t("statusNow")}</dt>
        <dd>{t("st_" + data.status) === "st_" + data.status ? data.status_label : t("st_" + data.status)}</dd>
      </dl>
      <ul className="files">
        {(data.evidence || []).map((e) => <EvidenceRow key={e.evidence_id} t={t} e={e} />)}
      </ul>
    </section>
  );
}

function Step({ n, t }) {
  return (
    <div className="steps" aria-label={t("step", { n })}>
      {[1, 2, 3, 4].map((i) => <span key={i} className={i <= n ? "on" : ""} />)}
      <span className="steps-label">{t("step", { n })}</span>
    </div>
  );
}
