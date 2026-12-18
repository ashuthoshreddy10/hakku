"""Deterministic draft verifier. No AI.

verify_packet: every date, time, provision and platform in a draft must come from the
confirmed facts and the rule pack; banned words are refused.
verify_translation: a translation must keep exactly the same dates, times, numbers,
provisions and [placeholders] as its English source, written with ASCII digits.
"""
from __future__ import annotations

import re
from collections import Counter

from . import wording as W
from .packet import PLACEHOLDERS, PLATFORM_NAMES

MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
DATE = re.compile(rf"\b\d{{1,2}} (?:{MONTHS}) \d{{4}}\b")
TIME = re.compile(r"\b\d{1,2}:\d{2}\b")
PROVISION = re.compile(r"\b(?:s\.\s?|Section\s|Rule\s)\d+(?:\(\d+\))?(?:\([a-z]\))?")
NUMBER = re.compile(r"\d+")
PLACEHOLDER = re.compile(r"\[[^\]\n]{1,80}\]")
NATIVE_DIGITS = re.compile(r"[\u0c66-\u0c6f\u0966-\u096f\u06f0-\u06f9\u0660-\u0669]")
LOOSE_DATE = re.compile(rf"\b(?:\d{{1,2}}[/-]\d{{1,2}}[/-]\d{{2,4}}|\d{{4}}-\d{{2}}-\d{{2}}|(?:{MONTHS})[a-z]* \d{{1,2}})\b")


def _problems_common(text: str) -> list[str]:
    out = []
    banned = W.find_banned(text)
    if banned:
        out.append(f"uses words Hakku must not use: {', '.join(banned)}")
    return out


def verify_packet(text: str, allowed: dict) -> dict:
    problems = _problems_common(text)
    reason = allowed.get("reason", "")
    scan = text.replace(reason, "") if reason else text  # the quoted reason is the platform's own words
    for d in set(DATE.findall(scan)):
        if d not in allowed["dates"]:
            problems.append(f"date not in confirmed facts or deadlines: {d}")
    for t in set(TIME.findall(scan)):
        if t not in allowed["dates"]:
            problems.append(f"time not in confirmed facts: {t}")
    for d in set(LOOSE_DATE.findall(scan)):
        problems.append(f"date in an unchecked format: {d}")
    for p in set(PROVISION.findall(scan)):
        norm = p.replace("Section ", "s.").replace("s. ", "s.")
        if norm not in allowed["citations"] and p not in allowed["citations"]:
            problems.append(f"provision not in the rule pack: {p}")
    for name in PLATFORM_NAMES.values():
        if not name.startswith("[") and name in scan and name not in allowed["platforms"]:
            problems.append(f"platform not confirmed: {name}")
    for ph in set(PLACEHOLDER.findall(scan)):
        if ph not in PLACEHOLDERS and ph != "[Platform name]" and ph != "[Platform grievance contact]":
            problems.append(f"unknown placeholder: {ph}")
    return {"ok": not problems, "problems": sorted(problems)}


def _invariants(text: str) -> dict:
    return {
        "dates": Counter(DATE.findall(text)),
        "times": Counter(TIME.findall(text)),
        "provisions": Counter(p.replace(" ", "") for p in PROVISION.findall(text)),
        "placeholders": Counter(PLACEHOLDER.findall(text)),
        "numbers": Counter(NUMBER.findall(text)),
    }


def verify_translation(source: str, translation: str) -> dict:
    problems = _problems_common(translation)
    if NATIVE_DIGITS.search(translation):
        problems.append("uses non-ASCII digits")
    if not translation.strip():
        problems.append("empty translation")
    a, b = _invariants(source), _invariants(translation)
    for kind in a:
        missing = a[kind] - b[kind]
        extra = b[kind] - a[kind]
        if missing:
            problems.append(f"{kind} missing: {', '.join(sorted(missing.elements()))}")
        if extra:
            problems.append(f"{kind} added: {', '.join(sorted(extra.elements()))}")
    return {"ok": not problems, "problems": problems}
