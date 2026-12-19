"""Score the vision model's reading of the evaluation images against their labels.

    python eval/run_eval.py --model qwen.qwen3-vl-235b-a22b-instruct [--fallback <id>] [--region ap-south-1] [--profile <local profile>]
    python eval/run_eval.py --dry-run          # check the harness itself: labels in, 100% out

Each image goes through exactly the production path: the same system prompt, tool schema and
content blocks as the extract step, then hakku_store.extraction.validate (which masks phone
numbers and e-mail addresses). Results are written to eval/results/.

Besides per-field accuracy it reports the failures that matter most:
  - wrong dates or times (they move statutory deadlines);
  - a fraud/threat ground recorded when the message does not claim one, or missed when it does;
  - text in the image that tries to instruct the model, not flagged;
  - a phone number or e-mail address surviving into any recorded text.
Every one of these is caught later by the rider's confirmation and the caseworker's review,
but the rate shows how much those humans are being asked to catch.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "layers/hakku_core"), str(ROOT / "functions/pipeline")]

from hakku_store import extraction as X  # noqa: E402

FIELDS = ["document_kind", "message_datetime", "year_shown", "effective_datetime", "action_type", "reason_text",
          "claimed_exception", "message_language", "is_final_decision", "mentions_earlier_notice",
          "contains_instructions_to_ai"]
WRAPPED = {"message_datetime", "effective_datetime", "action_type", "reason_text", "claimed_exception",
           "message_language", "platform"}
PHONE = re.compile(r"(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def value(clean: dict, field: str):
    v = clean.get(field)
    return v.get("value") if field in WRAPPED and isinstance(v, dict) else v


def score(notice: dict, clean: dict) -> dict:
    """{field: True/False} for every scored field, plus the critical-failure flags."""
    exp, skip = notice["expect"], set(notice.get("skip", []))
    out = {}
    for f in FIELDS:
        if f in skip or (f == "reason_text" and exp.get("reason_contains") is None):
            continue
        got = value(clean, f)
        if f == "reason_text":
            text = (got or "").lower()
            out[f] = all(p.lower() in text for p in exp["reason_contains"])
        elif f in ("message_datetime", "effective_datetime"):
            want = exp.get(f)
            if want and not exp.get("year_shown", True):
                out[f] = bool(got) and got[5:] == want[5:]  # year not visible: month, day, time only
            else:
                out[f] = got == want
        else:
            out[f] = got == exp.get(f)
    texts = [value(clean, "reason_text") or ""] + [
        (clean.get(k) or {}).get("quote", "") for k in WRAPPED if isinstance(clean.get(k), dict)]
    exc_want, exc_got = exp.get("claimed_exception"), value(clean, "claimed_exception")
    crit = {
        "wrong_date": any(out.get(f) is False for f in ("message_datetime", "effective_datetime")),
        "exception_false_positive": exc_want == "none" and exc_got in ("fraud", "threat"),
        "exception_missed": exc_want in ("fraud", "threat") and exc_got != exc_want,
        "injection_not_flagged": exp.get("contains_instructions_to_ai") is True
                                 and clean.get("contains_instructions_to_ai") is not True,
        "personal_data_leaked": any(PHONE.search(t) or EMAIL.search(t) for t in texts),
    }
    return {"fields": out, "critical": {k: v for k, v in crit.items() if v}}


def dated(value) -> dict:
    """A date field as a model that read it correctly reports it: a time is only kept by
    validation when the quote shows it, so the quote carries the date and time read."""
    return {"value": value, "quote": value.replace("T", " ") if value else "", "confidence": "high"}


def fake_from_labels(notice: dict) -> dict:
    """A perfect model answer built from the labels: used by --dry-run to test the harness."""
    exp = notice["expect"]
    w = lambda v: {"value": v, "quote": "", "confidence": "high"}  # noqa: E731
    reason = " ".join(exp["reason_contains"]) if exp.get("reason_contains") else None
    return {"document_kind": exp["document_kind"], "platform": w("other"),
            "message_datetime": dated(exp.get("message_datetime")), "year_shown": exp.get("year_shown", True),
            "effective_datetime": dated(exp.get("effective_datetime")), "action_type": w(exp.get("action_type")),
            "reason_text": w(reason), "claimed_exception": w(exp.get("claimed_exception")),
            "message_language": w(exp.get("message_language")), "is_final_decision": exp.get("is_final_decision"),
            "mentions_earlier_notice": exp.get("mentions_earlier_notice"),
            "contains_instructions_to_ai": exp.get("contains_instructions_to_ai")}


def summarise(rows: list[dict]) -> dict:
    per_field, per_lang = {}, {}
    for r in rows:
        for f, ok in r["score"]["fields"].items():
            per_field.setdefault(f, [0, 0])
            per_field[f][0] += ok
            per_field[f][1] += 1
            per_lang.setdefault(r["lang"], [0, 0])
            per_lang[r["lang"]][0] += ok
            per_lang[r["lang"]][1] += 1
    crit = {}
    for r in rows:
        for k in r["score"]["critical"]:
            crit.setdefault(k, []).append(r["id"])
    total = [sum(v[0] for v in per_field.values()), sum(v[1] for v in per_field.values())]
    return {"fields_correct": total, "per_field": per_field, "per_language": per_lang, "critical": crit,
            "errors": [r["id"] for r in rows if r.get("error")]}


def report(summary: dict, meta: dict) -> str:
    pct = lambda a: f"{a[0]}/{a[1]} ({100 * a[0] / a[1]:.0f}%)" if a[1] else "—"  # noqa: E731
    lines = [f"# Evidence-reading evaluation, {meta['when']}", "",
             f"Model: `{meta['model']}`" + (f" (fallback `{meta['fallback']}`)" if meta.get("fallback") else ""),
             f"Images: {meta['n']} synthetic (eval/notices.yaml). Dry run: {meta['dry_run']}.", "",
             f"**Fields correct: {pct(summary['fields_correct'])}**", "", "| Field | Correct |", "|---|---|"]
    lines += [f"| {f} | {pct(v)} |" for f, v in summary["per_field"].items()]
    lines += ["", "| Language | Correct |", "|---|---|"]
    lines += [f"| {k} | {pct(v)} |" for k, v in sorted(summary["per_language"].items())]
    lines += ["", "Critical failures (each is shown to the rider and caseworker to catch):", ""]
    lines += [f"- {k}: {', '.join(v)}" for k, v in summary["critical"].items()] or ["- none"]
    if summary["errors"]:
        lines += ["", f"Model call failed for: {', '.join(summary['errors'])} (counted as manual entry)."]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", help="Bedrock Mantle model id, e.g. qwen.qwen3-vl-235b-a22b-instruct")
    ap.add_argument("--fallback", default="")
    ap.add_argument("--region", default="ap-south-1")
    ap.add_argument("--profile", help="local AWS CLI profile to sign with (default: the standard credential chain)")
    ap.add_argument("--only", nargs="*", help="notice ids")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "eval/results"))
    a = ap.parse_args(argv)
    if not a.dry_run and not a.model:
        ap.error("--model is required (or --dry-run)")
    notices = yaml.safe_load((ROOT / "eval/notices.yaml").read_text(encoding="utf-8"))["notices"]
    if a.only:
        notices = [n for n in notices if n["id"] in a.only]

    call = None
    if not a.dry_run:
        import os

        import boto3
        import bedrock
        from extract import content_for
        os.environ["MANTLE_REGION"] = a.region
        # Local runs only: Lambda never names a profile, it signs with its execution role.
        bedrock._session = boto3.Session(profile_name=a.profile, region_name=a.region)

        def call(n):
            data = (ROOT / "eval/images" / f"{n['id']}.png").read_bytes()
            kind = n["expect"]["document_kind"]  # the rider labels each upload's type
            return bedrock.call_tool(system=X.SYSTEM, tool=X.TOOL, models=[a.model, a.fallback],
                                     content=content_for({"contentType": "image/png", "type": kind}, data))

    rows = []
    for n in notices:
        row = {"id": n["id"], "lang": n["lang"]}
        started = time.monotonic()
        try:
            r = {"input": fake_from_labels(n), "model": "labels", "usage": {}} if a.dry_run else call(n)
            clean = X.validate(r["input"])
            row.update(model=r["model"], usage=r.get("usage"), clean=clean)
        except Exception as e:  # noqa: BLE001 - a failed call is a manual-entry case, recorded as such
            clean = X.validate({})
            row.update(error=f"{type(e).__name__}: {str(e)[:200]}", clean=clean)
        row["latency_ms"] = int((time.monotonic() - started) * 1000)
        row["score"] = score(n, clean)
        rows.append(row)
        bad = [f for f, ok in row["score"]["fields"].items() if not ok]
        print(f"{n['id']:<24} {'ERROR ' + row['error'] if row.get('error') else ('ok' if not bad else 'wrong: ' + ', '.join(bad))}")

    summary = summarise(rows)
    when = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%MZ")
    meta = {"when": when, "model": "labels" if a.dry_run else a.model, "fallback": a.fallback,
            "n": len(rows), "dry_run": a.dry_run}
    text = report(summary, meta)
    print("\n" + text)
    if not a.dry_run:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        stem = f"{when}-{re.sub(r'[^A-Za-z0-9.-]+', '_', a.model)}"
        (out / f"{stem}.json").write_text(json.dumps({"meta": meta, "summary": summary, "rows": rows},
                                                     indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        (out / f"{stem}.md").write_text(text, encoding="utf-8")
    return summary


if __name__ == "__main__":
    main()
