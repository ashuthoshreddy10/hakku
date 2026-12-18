"""Deterministic complaint packet (English) built only from confirmed facts and rule results.

No AI writes this text. A model may translate it afterwards; the verifier then checks the
translation keeps every date, time, number, provision and placeholder.

Personal details (name, partner ID, phone) are never collected by Hakku: they appear as
[placeholders] that the caseworker fills in outside Hakku.
"""
from __future__ import annotations

from datetime import datetime

from . import wording as W
from .engine import parse_dt

PLATFORM_NAMES = {"zomato": "Zomato", "swiggy": "Swiggy", "zepto": "Zepto", "blinkit": "Blinkit", "uber": "Uber",
                  "ola": "Ola", "rapido": "Rapido", "other": "[Platform name]"}
ACTION_TEXT = {"full_block": "blocked", "temporary_suspension": "suspended", "fewer_orders": "restricted (fewer orders)",
               "payouts_held": "restricted (payouts held)", "not_sure": "restricted"}
VERIFY_MARK = "[check citation against G.O.Ms.No.18]"
PLACEHOLDERS = ("[Rider's name]", "[Partner ID]", "[Phone number registered with the platform]",
                "[Caseworker name]", "[Union name]", "[Date of filing]", VERIFY_MARK)
LETTER_RESULT = {W.FOUND: "found in the material the rider provided",
                 W.NOT_FOUND: "not found in the material the rider provided"}


def fmt_dt(value) -> str | None:
    dt = parse_dt(value)
    if dt is None:
        return None
    s = dt.strftime("%d %b %Y").lstrip("0")
    if isinstance(value, str) and "T" in value:
        s += dt.strftime(", %H:%M IST")
    return s


def fmt_date(iso_date: str) -> str:
    return datetime.fromisoformat(iso_date).strftime("%d %b %Y").lstrip("0")


def _v(facts: dict, name: str):
    f = facts.get(name)
    return f.get("value") if isinstance(f, dict) and f.get("confirmed") is True else None


def build(result: dict, facts: dict) -> dict:
    """result: Engine.evaluate output. facts: confirmed facts as passed to the engine."""
    platform = PLATFORM_NAMES.get(_v(facts, "platform") or "other", "[Platform name]")
    action = ACTION_TEXT.get(_v(facts, "action_type") or "not_sure", "restricted")
    notice = fmt_dt(_v(facts, "notice_datetime")) if _v(facts, "notice_present") else None
    effective = fmt_dt(_v(facts, "effective_datetime"))
    reason = _v(facts, "reason_text")
    target = (result.get("filing_target") or {}).get("label") or "[Platform grievance contact]"
    if (result.get("filing_target") or {}).get("kind") == "fallback":
        target = f"{platform} grievance redressal / Internal Dispute Resolution Committee"

    sections = []
    what = []
    if notice:
        what.append(f"On {notice}, {platform} sent the rider a message stating that their ID was {action}.")
    else:
        what.append(f"The rider's ID on {platform} was {action}. No written message about this was found "
                    f"in the material the rider provided.")
    what.append(f"The restriction took effect on {effective}." if effective
                else "The date the restriction took effect was not stated in the material provided.")
    end = "" if reason and reason.rstrip()[-1:] in ".!?" else "."
    what.append(f'The reason given was: "{reason}"{end}' if reason
                else "No reason was found in the material the rider provided.")
    claimed = result.get("claimed_exception")
    if claimed:
        what.append(f"The message cites {claimed['exception']}. This is recorded as the platform's stated ground; "
                    f"the rider asks for the details behind it.")
    sections.append({"heading": "What happened", "paragraphs": what})

    checks = []
    for c in result.get("checks", []):
        if c["result"] in (W.FOUND, W.NOT_FOUND):
            mark = f" {VERIFY_MARK}" if c["verify"] else ""
            checks.append(f"{c['label']} ({c['citation']}): {LETTER_RESULT[c['result']]}.{mark}")
    if checks:
        sections.append({"heading": "What the material provided shows", "paragraphs": checks})

    requests = [
        "1. If a written notice with reasons was issued under s.14, please provide a copy, with its date.",
        "2. Please give the rider an opportunity to respond to the reasons, as part of a due enquiry under s.14.",
        "3. Under s.12, please state whether the decision was made or proposed by an automated system and "
        "whether a person reviewed it.",
        "4. Please acknowledge receipt of this complaint and share its reference number.",
    ]
    sections.append({"heading": "Requests", "paragraphs": requests})

    header = [
        f"To: {target}",
        "From: [Rider's name], [Partner ID], [Phone number registered with the platform]",
        "Through: [Caseworker name], [Union name]",
        "Date: [Date of filing]",
        f"Subject: Complaint about the {action} ID of a gig worker in Telangana, under the Telangana Platform "
        "Based Gig Workers (Registration, Social Security and Welfare) Act, 2026",
    ]
    footer = ("Prepared with Hakku from material provided by the rider and reviewed by the caseworker named above. "
              "Not legal advice.")
    text = "\n".join(header) + "\n\n" + "\n\n".join(
        s["heading"] + "\n" + "\n".join(s["paragraphs"]) for s in sections) + "\n\n" + footer
    return {"language": "en", "header": header, "sections": sections, "footer": footer, "text": text,
            "rule_pack": result.get("rule_pack")}


def allowed_tokens(result: dict, facts: dict) -> dict:
    """Everything a packet may state: dates from confirmed facts, provisions from the rule pack."""
    dates = set()
    for name in ("notice_datetime", "effective_datetime", "earlier_notice_datetime", "reasons_datetime"):
        v = _v(facts, name)
        if v:
            dates.add(fmt_dt(v).split(",")[0])
            if "," in (fmt_dt(v) or ""):
                dates.add(fmt_dt(v).split(", ")[1].replace(" IST", ""))
    for d in result.get("deadlines", []):
        if d.get("due"):
            dates.add(fmt_date(d["due"]))
    citations = " ".join(i["citation"] for s in ("gates", "checks", "judgment_items") for i in result.get(s, []))
    citations += " s.12 s.14 Act, 2026"
    platform = _v(facts, "platform")
    return {"dates": dates, "citations": citations,
            "platforms": {PLATFORM_NAMES[platform]} if platform in PLATFORM_NAMES else set(),
            "reason": _v(facts, "reason_text") or ""}
