import { useEffect, useRef } from "react";
import { reveal, startSnowCap, startSnowfall } from "../lib/winter.js";
import { MotionToggle, useStill } from "./Winter.jsx";

// The public landing page: a winter night in Hyderabad, snow that drifts away from your finger,
// a wordmark that collects snow, and the case flow and AWS services revealed as you scroll.
// Copy is English only, like the rest of the home page; the rider screens carry the translations.

const STEPS = [
  { k: "01", title: "A caseworker opens the case", body: "The union caseworker creates a case and sends the rider one private link. No app to install, no account for the rider." },
  { k: "02", title: "The rider adds evidence", body: "Screenshots of the block notice and a voice note, in Telugu, Hindi or English. Each file is fingerprinted and locked the moment it arrives." },
  { k: "03", title: "AI extracts, the rider confirms", body: "A model reads the screenshots and the voice note. Nothing it finds is used until the rider confirms it, fact by fact." },
  { k: "04", title: "Code checks the rules", body: "A rule engine applies the mechanical parts of Telangana Act 21 of 2026 to confirmed facts only, and works out the deadlines that are already running." },
  { k: "05", title: "A caseworker decides", body: "Judgment calls go to a person. The caseworker reviews the packet, approves it, and records the platform's acknowledgement when one arrives." },
];

const AWS = [
  { name: "Amazon Bedrock", role: "Reads the screenshots and drafts the translated packet" },
  { name: "Amazon Transcribe", role: "Turns the voice note into text" },
  { name: "AWS Step Functions", role: "Runs the case pipeline and escalates on any failure" },
  { name: "AWS Lambda", role: "Fourteen small functions, one job each" },
  { name: "Amazon S3 Object Lock", role: "Keeps every evidence file unchanged, encrypted with AWS KMS" },
  { name: "Amazon DynamoDB", role: "Holds the case and its hash-chained event log" },
  { name: "Amazon Cognito", role: "Signs in caseworkers; riders use a private link" },
  { name: "EventBridge Scheduler", role: "Sends a reminder before each deadline" },
  { name: "API Gateway + Amplify", role: "Serves the API and this site" },
];

function Reveal({ as: Tag = "div", className = "", delay = 0, children, ...rest }) {
  const ref = useRef(null);
  useEffect(() => reveal(ref.current), []);
  return <Tag ref={ref} className={`rv ${className}`} style={{ "--d": `${delay}ms` }} {...rest}>{children}</Tag>;
}

function Skyline() {
  // A simple night skyline with a four-minaret gateway at its centre. Windows flicker gently.
  const windows = [];
  // [x, width, height] of plain blocks either side of the gateway, across a 1280-wide strip.
  const blocks = [[0, 70, 60], [64, 46, 90], [114, 60, 54], [178, 40, 76], [222, 64, 104], [290, 52, 66], [346, 70, 88], [420, 48, 58], [472, 60, 78], [536, 40, 62],
    [744, 50, 70], [798, 66, 58], [868, 44, 96], [916, 58, 64], [978, 70, 84], [1052, 46, 56], [1102, 64, 100], [1170, 50, 68], [1224, 56, 80]];
  blocks.forEach(([x, w, h], b) => {
    for (let r = 0; r < Math.floor(h / 16); r++) {
      for (let c = 0; c < Math.floor(w / 14); c++) {
        if ((r * 7 + c * 3 + b) % 4 === 0) windows.push([x + 6 + c * 14, 160 - h + 8 + r * 16, (r + c + b) % 5]);
      }
    }
  });
  return (
    <svg className="skyline" viewBox="0 0 1280 160" preserveAspectRatio="xMidYMax slice" aria-hidden="true">
      <g fill="#050b16">
        {blocks.map(([x, w, h]) => <rect key={x} x={x} y={160 - h} width={w} height={h} />)}
        <g transform="translate(320 0)">
          <path d="M236 160V96h20V58l6-10 6 10v38h104V58l6-10 6 10v38h20v64H346v-30a26 26 0 0 0-52 0v30z" />
          <rect x="262" y="40" width="4" height="10" /><rect x="374" y="40" width="4" height="10" />
          <path d="M296 96c0-14 12-22 24-26 12 4 24 12 24 26z" />
        </g>
      </g>
      <g className="win">
        {windows.map(([x, y, n], i) => <rect key={i} x={x} y={y} width="4" height="5" style={{ "--n": n }} />)}
      </g>
    </svg>
  );
}

function DeadlineRing() {
  // A clock that fills as the page loads: the law's time keeps running after a block.
  return (
    <svg className="ring" viewBox="0 0 120 120" aria-hidden="true">
      <circle cx="60" cy="60" r="50" className="ring-track" />
      <circle cx="60" cy="60" r="50" className="ring-fill" pathLength="100" />
      <g className="ring-hand"><line x1="60" y1="60" x2="60" y2="22" /></g>
      <circle cx="60" cy="60" r="4" className="ring-dot" />
    </svg>
  );
}

export default function Landing({ preview, onPreview, tagline, season, footer }) {
  const snow = useRef(null);
  const mark = useRef(null);
  const still = useStill();

  useEffect(() => startSnowfall(snow.current), [still]);
  useEffect(() => {
    let stop = () => {}, live = true;
    // Wait for the web font so the letter tops are measured on the real glyphs.
    const go = () => { if (live) stop = startSnowCap(mark.current); };
    if (document.fonts?.ready) document.fonts.ready.then(go); else go();
    return () => { live = false; stop(); };
  }, [still]);

  return (
    <div className={`landing${still ? " still" : ""}`}>
      <section className="hero">
        <MotionToggle />
        <canvas ref={snow} className="snow" aria-hidden="true" />
        <div className="fog f1" aria-hidden="true" /><div className="fog f2" aria-hidden="true" />
        <div className="moon" aria-hidden="true" />
        <div className="hero-inner">
          <p className="eyebrow">Winter Hacks 2026 · Hyderabad</p>
          <h1 className="sr-only">Hakku</h1>
          <canvas ref={mark} className="wordmark" aria-hidden="true" />
          <p className="te-word" lang="te" aria-hidden="true">హక్కు · “right”</p>
          <p className="hero-lead">{tagline}</p>
          <p className="hero-season">{season}</p>
          <div className="cta">
            <a className="btn-snow" href="/replay">Replay a synthetic case <span aria-hidden="true">→</span></a>
            <a className="btn-ghost" href="/cw">Caseworker console</a>
          </div>
          {preview ? (
            <button className="btn-ghost small" onClick={onPreview}>Start a synthetic preview case</button>
          ) : (
            <p className="hero-fine">Riders: open the link your union sent you.</p>
          )}
          <p className="hint" aria-hidden="true">Move your finger or cursor through the snow</p>
        </div>
        <Skyline />
      </section>

      <section className="band principle">
        <Reveal as="p" className="motto">
          <span>AI extracts.</span> <span>The rider verifies.</span> <span>Code checks the rules.</span> <span>A caseworker decides.</span>
        </Reveal>
      </section>

      <section className="band flow">
        <div className="wrap">
          <Reveal as="h2" className="sec-title">How Hakku works</Reveal>
          <ol className="flow-steps">
            {STEPS.map((s, i) => (
              <Reveal as="li" key={s.k} className="step" delay={i * 90}>
                <span className="step-k">{s.k}</span>
                <div><h3>{s.title}</h3><p>{s.body}</p></div>
              </Reveal>
            ))}
          </ol>
        </div>
      </section>

      <section className="band clock">
        <div className="wrap clock-grid">
          <Reveal className="ring-wrap"><DeadlineRing /></Reveal>
          <Reveal delay={120}>
            <h2 className="sec-title">The clock starts at the block</h2>
            <p>
              Under the Act, some time limits run from the day of the block, whether or not anyone
              is counting. Hakku works them out from confirmed facts, counts working days with a
              holiday list that errs early, and sends reminders before each one. It never shows
              "Filed" until the platform's acknowledgement is recorded.
            </p>
          </Reveal>
        </div>
      </section>

      <section className="band aws">
        <div className="wrap">
          <Reveal as="h2" className="sec-title">Built on AWS, in Mumbai (ap-south-1)</Reveal>
          <div className="aws-grid">
            {AWS.map((a, i) => (
              <Reveal key={a.name} className="aws-card" delay={i * 60}>
                <strong>{a.name}</strong><span>{a.role}</span>
              </Reveal>
            ))}
          </div>
        </div>
      </section>

      <footer className="land-foot">
        <p>{footer}</p>
        <p>Team AegisLoop · Synthetic cases only on this demo.</p>
      </footer>
    </div>
  );
}
