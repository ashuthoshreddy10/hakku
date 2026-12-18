"""User-facing wording. One place, so the banned-words test can cover all of it.

Hard rule: Hakku never says a block is illegal or a violation. It reports what was
or was not found in the material the rider provided.
"""

# Result codes (stable, stored in DynamoDB) -------------------------------
FOUND = "found"
NOT_FOUND = "not_found_in_material"
NOT_APPLICABLE = "not_applicable"
ASK_RIDER = "ask_rider"
NEEDS_REVIEW = "needs_caseworker_review"
WAITING = "waiting_for_confirmed_fact"

RESULT_TEXT = {
    FOUND: "Found in the material you provided",
    NOT_FOUND: "Not found in the material you provided",
    NOT_APPLICABLE: "Not applicable",
    ASK_RIDER: "The rider mentioned an earlier notice that was not uploaded. Ask the rider for it",
    NEEDS_REVIEW: "For caseworker review",
    WAITING: "Waiting for the rider to confirm this fact",
}

# Gate outcomes ---------------------------------------------------------------
GATE_PASS = "pass"
GATE_REVIEW = "coverage_needs_review"
GATE_FAIL = "does_not_apply"

GATE_TEXT = {
    GATE_PASS: "Applies",
    GATE_REVIEW: "Coverage needs review",
    GATE_FAIL: "Telangana rule pack does not apply",
}

CLAIMED_EXCEPTION_TEXT = "Claimed by the platform: {exception}. Hakku does not treat this as established."
VERIFY_TEXT = "Verify against the G.O. text"
NOT_LEGAL_ADVICE = "Not legal advice. A union caseworker reviews every case."
DEADLINE_NOT_COMPUTED = "Not computed: {why}"
DEADLINE_STARTS_WHEN_FILED = "Starts when the filing acknowledgement is recorded"
ROLLED_FORWARD = "Falls on {reason}; rolled forward from {original}. Aim for {original} to be safe."
CALENDAR_UNVERIFIED = "Holiday calendar for {years} not yet checked against the official list"

BANNED_WORDS = ("illegal", "illegally", "unlawful", "violation", "violated", "violates", "breach", "guilty")


def find_banned(text: str) -> list[str]:
    low = text.lower()
    return [w for w in BANNED_WORDS if w in low]
