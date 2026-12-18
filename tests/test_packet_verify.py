"""Packet text and the deterministic verifier."""
import pytest

from hakku_rules import packet, verify
from hakku_rules.engine import Engine

from conftest import c


@pytest.fixture
def case(engine, srinu):
    srinu["platform"] = c("zomato")
    platforms = {"weekly_off": ["SUN"], "fallback_target": "x", "platforms": {
        "zomato": {"display": "Zomato", "workers_100_plus": True, "idrc_confirmed": False}}}
    r = Engine(engine.pack, engine.cal, platforms).evaluate(srinu)
    p = packet.build(r, srinu)
    return r, srinu, p, packet.allowed_tokens(r, srinu)


def test_packet_states_only_confirmed_facts(case):
    r, facts, p, allowed = case
    t = p["text"]
    assert "On 31 Dec 2026, 21:40 IST, Zomato sent the rider a message" in t
    assert '"multiple customer complaints"' in t
    assert "not found in the material the rider provided" in t
    assert "material you provided" not in t
    assert "[Rider's name]" in t  # personal details never collected
    assert verify.verify_packet(t, allowed) == {"ok": True, "problems": []}


def test_rule_level_citations_marked_for_checking(case):
    t = case[2]["text"]
    for line in t.splitlines():
        if "Rule 8" in line and line.endswith("."):
            pytest.fail("Rule-level line without verify mark: " + line)
    assert packet.VERIFY_MARK in t


def test_missing_facts_are_said_plainly(engine, srinu):
    for k in ("notice_datetime", "reason_text", "effective_datetime"):
        del srinu[k]
    srinu["notice_present"] = c(False)
    r = engine.evaluate(srinu)
    t = packet.build(r, srinu)["text"]
    assert "No written message about this was found in the material the rider provided." in t
    assert "No reason was found" in t and "was not stated" in t


def test_claimed_exception_is_a_claim(engine, srinu):
    srinu["claimed_exception"] = c("fraud")
    t = packet.build(engine.evaluate(srinu), srinu)["text"]
    assert "stated ground" in t


@pytest.mark.parametrize("edit,problem", [
    (lambda t: t.replace("31 Dec 2026", "30 Dec 2026", 1), "date not in confirmed facts"),
    (lambda t: t + "\nSee s.99.", "provision not in the rule pack"),
    (lambda t: t + "\nThe block was illegal.", "must not use"),
    (lambda t: t + "\nSwiggy also blocked him.", "platform not confirmed"),
    (lambda t: t + "\nOn 12/01/2027 we called.", "unchecked format"),
    (lambda t: t.replace("21:40", "22:40", 1), "time not in confirmed facts"),
    (lambda t: t + "\n[Insert threat here]", "unknown placeholder"),
])
def test_verifier_rejects_tampered_drafts(case, edit, problem):
    _, _, p, allowed = case
    res = verify.verify_packet(edit(p["text"]), allowed)
    assert not res["ok"] and any(problem in x for x in res["problems"])


def test_quoted_reason_is_not_scanned(engine, srinu):
    srinu["reason_text"] = c("Order on 2 Jan 2027 had issues; Swiggy policy")
    srinu["platform"] = c("zomato")
    r = engine.evaluate(srinu)
    p = packet.build(r, srinu)
    assert verify.verify_packet(p["text"], packet.allowed_tokens(r, srinu))["ok"]


SRC = "On 31 Dec 2026, 21:40 IST, Zomato blocked [Partner ID] under s.14 and Rule 8. Request 1. Request 2."


def test_translation_keeping_invariants_passes():
    te = "31 Dec 2026, 21:40 IST న, Zomato [Partner ID] ను s.14 మరియు Rule 8 కింద బ్లాక్ చేసింది. అభ్యర్థన 1. అభ్యర్థన 2."
    assert verify.verify_translation(SRC, te)["ok"]


@pytest.mark.parametrize("bad,problem", [
    ("30 Dec 2026, 21:40 IST Zomato [Partner ID] s.14 Rule 8 1 2", "dates missing"),
    ("31 Dec 2026, 21:40 IST Zomato s.14 Rule 8 1 2", "placeholders missing"),
    ("31 Dec 2026, 21:40 IST Zomato [Partner ID] s.14 Rule 8 1 2 3", "numbers added"),
    ("31 Dec 2026, 21:40 IST Zomato [Partner ID] s.14 Rule 8 ౧ 2", "non-ASCII digits"),
    ("31 Dec 2026, 21:40 IST Zomato [Partner ID] s.14 1 2", "provisions missing"),
    ("", "empty"),
])
def test_translation_drift_rejected(bad, problem):
    res = verify.verify_translation(SRC, bad)
    assert not res["ok"] and any(problem in x for x in res["problems"])


def test_reason_ending_in_full_stop_gets_no_second_one(srinu):
    from hakku_rules import packet as P
    from hakku_rules.engine import evaluate
    facts = {**srinu, "reason_text": {**srinu["reason_text"], "value": "Multiple customer complaints."}}
    text = P.build(evaluate(facts), facts)["text"]
    assert '"Multiple customer complaints."' in text and '".' not in text.split("reason given was")[1][:60]
