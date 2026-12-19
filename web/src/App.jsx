import { Suspense, lazy, useCallback, useEffect, useState } from "react";
import { api, createPreviewCase, isMock } from "./lib/api.js";
import { LANGS, LANG_NAMES, translator } from "./lib/i18n.js";
import { ConfirmScreen, ConsentScreen, LanguageScreen, QuestionsScreen, SentScreen, UploadScreen } from "./screens/Rider.jsx";

// The rider link is /r/<caseId>#t=<token>. The token is moved into sessionStorage and
// removed from the address bar at once, so it is not left on screen or in history.
function readLink() {
  const m = window.location.pathname.match(/^\/r\/(c_[0-9a-f]{20})\/?$/);
  if (!m) return null;
  const id = m[1];
  const key = `hakku-link-${id}`;
  const hash = new URLSearchParams(window.location.hash.slice(1));
  if (hash.get("t")) {
    sessionStorage.setItem(key, hash.get("t"));
    window.history.replaceState(null, "", window.location.pathname);
  }
  return { id, token: sessionStorage.getItem(key) };
}

const CaseworkerApp = lazy(() => import("./screens/Caseworker.jsx"));
const ReplayApp = lazy(() => import("./screens/Caseworker.jsx").then((m) => ({ default: m.ReplayApp })));

export default function App() {
  const [link] = useState(readLink);
  if (window.location.pathname === "/replay") {
    document.documentElement.lang = "en";
    return <Suspense fallback={<div className="spinner" />}><ReplayApp /></Suspense>;
  }
  if (window.location.pathname === "/cw" || window.location.pathname.startsWith("/cw/")) {
    document.documentElement.lang = "en";
    return <Suspense fallback={<div className="spinner" />}><CaseworkerApp /></Suspense>;
  }
  if (!link) return <Home />;
  return <Rider link={link} />;
}

function Rider({ link }) {
  const [lang, setLang] = useState(() => sessionStorage.getItem("hakku-lang"));
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [editAnswers, setEditAnswers] = useState(false);
  const t = translator(lang || "en");

  const load = useCallback(async () => {
    setError(null);
    if (!link.token) {
      setError({ status: 404 });
      return;
    }
    try {
      const d = await api.getCase(link.id, link.token);
      setData(d);
      if (d.language && !sessionStorage.getItem("hakku-lang")) pickLang(d.language);
    } catch (e) {
      setError(e);
    }
  }, [link]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => { document.documentElement.lang = lang || "en"; }, [lang]);

  function pickLang(l) {
    sessionStorage.setItem("hakku-lang", l);
    setLang(l);
  }

  let body;
  if (error) {
    const msg = error.status === 410 ? "linkExpired" : error.status === 0 ? "network" : error.status === 404 ? "linkInvalid" : null;
    body = (
      <section className="screen">
        <p className="error" role="alert">{msg ? t(msg) : error.message}</p>
        {error.status === 0 && <button className="primary" onClick={load}>{t("retry")}</button>}
      </section>
    );
  } else if (!data) {
    body = <section className="screen"><div className="spinner" aria-label="loading" /></section>;
  } else if (!lang) {
    body = <LanguageScreen t={t} onPick={pickLang} />;
  } else if (data.status === "draft") {
    body = <ConsentScreen t={t} lang={lang} data={data} link={link} onDone={setData} />;
  } else if (data.status === "intake" && (!data.answers_complete || editAnswers)) {
    body = <QuestionsScreen t={t} data={data} link={link} onDone={(d) => { setData(d); setEditAnswers(false); }} />;
  } else if (data.status === "intake") {
    body = <UploadScreen t={t} data={data} link={link} onChange={setData} onEditAnswers={() => setEditAnswers(true)} />;
  } else if (data.status === "waiting_for_rider_confirmation" && data.confirm && !data.facts_confirmed) {
    body = <ConfirmScreen t={t} data={data} link={link} onDone={setData} />;
  } else {
    body = <SentScreen t={t} data={data} onPoll={load} />;
  }

  return (
    <Shell t={t} lang={lang} onLang={pickLang} badge={data?.synthetic ? data.badge : null}>
      {body}
    </Shell>
  );
}

function Shell({ t, lang, onLang, badge, children }) {
  return (
    <div className="app">
      {isMock && <div className="preview-banner" lang="en">Local preview: no backend connected. Files stay in this browser.</div>}
      <header className="top">
        <span className="brand">{t("appName")}</span>
        {lang && (
          <select className="lang-switch" value={lang} onChange={(e) => onLang(e.target.value)} aria-label="Language">
            {LANGS.map((l) => <option key={l} value={l}>{LANG_NAMES[l]}</option>)}
          </select>
        )}
      </header>
      {badge && <div className="synthetic" lang="en">{badge}</div>}
      <main>{children}</main>
      <footer className="foot">{t("notLegalAdvice")}</footer>
    </div>
  );
}

function Home() {
  const t = translator("en");
  return (
    <Shell t={t} lang={null}>
      <section className="screen">
        <h1>Hakku</h1>
        <p className="lead">{t("tagline")}</p>
        <p className="season">{t("season")}</p>
        {isMock ? (
          <>
            <p>This preview runs the rider screens against an in-browser stand-in for the API.</p>
            <button className="primary" onClick={() => {
              const { id, token } = createPreviewCase();
              window.location.assign(`/r/${id}#t=${token}`);
            }}>Start a synthetic preview case</button>
          </>
        ) : (
          <p>Open the link your union sent you.</p>
        )}
        <p className="fine"><a href="/replay">Replay a synthetic case (no login)</a> · <a href="/cw">Caseworker console</a></p>
      </section>
    </Shell>
  );
}
