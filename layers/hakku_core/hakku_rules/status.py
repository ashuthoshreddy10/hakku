"""Case status machine. Hakku never marks a complaint filed on its own."""
from __future__ import annotations

DRAFT = "draft"                                   # created by caseworker, waiting for rider consent
INTAKE = "intake"                                 # consent recorded, rider uploading evidence
PROCESSING = "processing"                         # submitted; evidence being read
WAITING_RIDER_CONFIRMATION = "waiting_for_rider_confirmation"
WAITING_CASEWORKER_REVIEW = "waiting_for_caseworker_review"
READY_FOR_FILING = "ready_for_filing"
FILED_ACK_RECORDED = "filed_acknowledgement_recorded"
CLOSED = "closed"

LABELS = {
    DRAFT: "Waiting for rider consent",
    INTAKE: "Collecting evidence",
    PROCESSING: "Reading the evidence",
    WAITING_RIDER_CONFIRMATION: "Waiting for rider to confirm facts",
    WAITING_CASEWORKER_REVIEW: "Waiting for caseworker review",
    READY_FOR_FILING: "Ready for filing",
    FILED_ACK_RECORDED: "Filed (acknowledgement recorded)",
    CLOSED: "Closed",
}

_ALLOWED = {
    DRAFT: {INTAKE, CLOSED},
    INTAKE: {PROCESSING, CLOSED},
    PROCESSING: {WAITING_RIDER_CONFIRMATION, INTAKE, CLOSED},
    WAITING_RIDER_CONFIRMATION: {WAITING_CASEWORKER_REVIEW, CLOSED},
    WAITING_CASEWORKER_REVIEW: {READY_FOR_FILING, WAITING_RIDER_CONFIRMATION, CLOSED},
    READY_FOR_FILING: {FILED_ACK_RECORDED, WAITING_CASEWORKER_REVIEW, CLOSED},
    FILED_ACK_RECORDED: {CLOSED},
    CLOSED: set(),
}


class TransitionError(ValueError):
    pass


def transition(current: str, target: str, *, actor_role: str, acknowledgement: dict | None = None,
               consent_recorded: bool = False, identity_verified: bool = False,
               evidence_count: int = 0) -> str:
    if target not in _ALLOWED.get(current, set()):
        raise TransitionError(f"{current} -> {target} not allowed")
    if target == INTAKE and not consent_recorded:
        raise TransitionError("consent and union authorisation must be recorded first")
    if target == PROCESSING and evidence_count < 1:
        raise TransitionError("at least one sealed evidence file is needed")
    if target == READY_FOR_FILING:
        if actor_role != "caseworker":
            raise TransitionError("only a caseworker can approve")
        if not identity_verified:
            raise TransitionError("caseworker must verify rider identity before approval")
    if target == FILED_ACK_RECORDED:
        if actor_role != "caseworker":
            raise TransitionError("only a caseworker can record filing")
        ack = acknowledgement or {}
        if not (ack.get("reference") or ack.get("evidence_id")) or not ack.get("received_at"):
            raise TransitionError("filing needs an acknowledgement reference or file, and its date")
    return target
