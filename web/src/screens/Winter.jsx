import { useEffect, useRef } from "react";
import { startSnowCap, startSnowfall } from "../lib/winter.js";

// Shared winter pieces for every page: a snowy night band behind a header, and the
// snow-capped wordmark. Both are decoration only (aria-hidden); the text stays in the DOM.

export function SnowBand({ density = 0.8, max = 90, className = "" }) {
  const ref = useRef(null);
  useEffect(() => startSnowfall(ref.current, { density, max }), [density, max]);
  return <canvas ref={ref} className={`snow-band ${className}`} aria-hidden="true" />;
}

export function SnowMark({ text, className = "" }) {
  const ref = useRef(null);
  useEffect(() => {
    let stop = () => {}, live = true;
    const go = () => { if (live) stop = startSnowCap(ref.current, { text, autoWidth: true, spawn: 0.5 }); };
    if (document.fonts?.ready) document.fonts.ready.then(go); else go();
    return () => { live = false; stop(); };
  }, [text]);
  return (
    <span className={`snow-mark ${className}`}>
      <canvas ref={ref} aria-hidden="true" />
      <span className="sr-only">{text}</span>
    </span>
  );
}
