import { useEffect, useRef, useState } from "react";
import { reducedMotion, setMotion, startSnowCap, startSnowfall, watchMotion } from "../lib/winter.js";

// True while motion is off; re-renders when the device setting or the snow switch changes.
export function useStill() {
  const [still, setStill] = useState(reducedMotion);
  useEffect(() => watchMotion(setStill), []);
  return still;
}

export function MotionToggle() {
  const still = useStill();
  return (
    <button className="motion-toggle" aria-pressed={!still} onClick={() => setMotion(still)}>
      <svg viewBox="-12 -12 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
        <path d="M0-10V10M-8.7-5 8.7 5M-8.7 5 8.7-5" />
      </svg>
      {still ? "Turn snow on" : "Pause snow"}
    </button>
  );
}

// Shared winter pieces for every page: a snowy night band behind a header, and the
// snow-capped wordmark. Both are decoration only (aria-hidden); the text stays in the DOM.

export function SnowBand({ density = 0.8, max = 90, className = "" }) {
  const ref = useRef(null);
  const still = useStill();
  useEffect(() => startSnowfall(ref.current, { density, max }), [density, max, still]);
  return <canvas ref={ref} className={`snow-band ${className}`} aria-hidden="true" />;
}

export function SnowMark({ text, className = "" }) {
  const ref = useRef(null);
  const still = useStill();
  useEffect(() => {
    let stop = () => {}, live = true;
    const go = () => { if (live) stop = startSnowCap(ref.current, { text, autoWidth: true, spawn: 0.5 }); };
    if (document.fonts?.ready) document.fonts.ready.then(go); else go();
    return () => { live = false; stop(); };
  }, [text, still]);
  return (
    <span className={`snow-mark ${className}`}>
      <canvas ref={ref} aria-hidden="true" />
      <span className="sr-only">{text}</span>
    </span>
  );
}
