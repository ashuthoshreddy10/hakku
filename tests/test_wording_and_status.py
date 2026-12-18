import json
from pathlib import Path

import pytest

from hakku_rules import status as S
from hakku_rules import wording as W
from hakku_rules.engine import Engine

from conftest import c

ROOT = Path(__file__).resolve().parents[1] / "layers" / "hakku_core" / "hakku_rules"


def _all_strings():
    for k, v in vars(W).items():
        if k.startswith("_"):
            continue
        if isinstance(v, str) and k != "BANNED_WORDS":
            yield k, v
        if isinstance(v, dict):
            for kk, vv in v.items():
                yield f"{k}.{kk}", vv
    yield from S.LABELS.items()


@pytest.mark.parametrize("name,text", list(_all_strings()))
def test_no_banned_words_in_wording(name, text):
    assert W.find_banned(text) == [], name


def test_no_banned_words_in_rulepack_or_config():
    for p in (ROOT / "data").rglob("*.yaml"):
        assert W.find_banned(p.read_text(encoding="utf-8")) == [], p.name


@pytest.mark.parametrize("mutate", [
    {},
    {"claimed_exception": c("fraud")},
    {"action_type": c("payouts_held")},
    {"work_state": c("KA")},
    {"earlier_warning_reported": c("yes")},
])
def test_no_banned_words_in_engine_output(engine, srinu, mutate):
    srinu.update(mutate)
    assert W.find_banned(json.dumps(engine.evaluate(srinu))) == []


# -- status machine --------------------------------------------------------------

def test_happy_path_ends_at_ready_not_filed():
    s = S.transition(S.DRAFT, S.INTAKE, actor_role="rider", consent_recorded=True)
    s = S.transition(s, S.PROCESSING, actor_role="rider", evidence_count=1)
    s = S.transition(s, S.WAITING_RIDER_CONFIRMATION, actor_role="system")
    s = S.transition(s, S.WAITING_CASEWORKER_REVIEW, actor_role="system")
    s = S.transition(s, S.READY_FOR_FILING, actor_role="caseworker", identity_verified=True)
    assert s == S.READY_FOR_FILING
    assert S.LABELS[s] == "Ready for filing"


def test_no_consent_no_progress():
    with pytest.raises(S.TransitionError):
        S.transition(S.DRAFT, S.INTAKE, actor_role="rider", consent_recorded=False)


def test_no_evidence_no_submit():
    with pytest.raises(S.TransitionError):
        S.transition(S.INTAKE, S.PROCESSING, actor_role="rider", evidence_count=0)


def test_rider_cannot_approve():
    with pytest.raises(S.TransitionError):
        S.transition(S.WAITING_CASEWORKER_REVIEW, S.READY_FOR_FILING, actor_role="rider", identity_verified=True)


def test_approval_requires_identity_check():
    with pytest.raises(S.TransitionError):
        S.transition(S.WAITING_CASEWORKER_REVIEW, S.READY_FOR_FILING, actor_role="caseworker")


def test_cannot_skip_to_filed():
    with pytest.raises(S.TransitionError):
        S.transition(S.WAITING_CASEWORKER_REVIEW, S.FILED_ACK_RECORDED, actor_role="caseworker",
                     acknowledgement={"reference": "x", "received_at": "2027-01-02"})


@pytest.mark.parametrize("ack", [None, {}, {"reference": "ACK-1"}, {"received_at": "2027-01-02"}])
def test_filed_needs_acknowledgement(ack):
    with pytest.raises(S.TransitionError):
        S.transition(S.READY_FOR_FILING, S.FILED_ACK_RECORDED, actor_role="caseworker", acknowledgement=ack)


def test_filed_with_acknowledgement():
    s = S.transition(S.READY_FOR_FILING, S.FILED_ACK_RECORDED, actor_role="caseworker",
                     acknowledgement={"reference": "ACK-1", "received_at": "2027-01-02"})
    assert S.LABELS[s] == "Filed (acknowledgement recorded)"
