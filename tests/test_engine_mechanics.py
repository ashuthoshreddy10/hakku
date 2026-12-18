"""Engine mechanics with fixture values. See conftest for why no legal values are asserted."""
import json

import pytest

from hakku_rules import wording as W
from hakku_rules.engine import Engine
from hakku_rules.rulepack import RulePackError, validate

from conftest import c, u


def by(result, section):
    return {x["id"]: x for x in result[section]}


# -- the demo case ---------------------------------------------------------

def test_srinu_immediate_block_seven_day_not_found(engine, srinu):
    r = engine.evaluate(srinu)
    chk = by(r, "checks")
    assert r["applies"] is True
    assert chk["written_notice"]["result"] == W.FOUND
    assert chk["seven_day_notice"]["result"] == W.NOT_FOUND
    assert chk["seven_day_notice"]["interval_days"] == 0
    assert chk["seven_day_notice"]["result_text"] == "Not found in the material you provided"
    assert chk["earlier_notice"]["result"] == W.NOT_APPLICABLE
    assert chk["reasons_within_24h"]["result"] == W.FOUND      # reason printed on the notice
    assert chk["notice_language"]["result"] == W.NOT_FOUND     # English notice, Telugu rider
    assert r["timeline"]["immediate"] is True


def test_srinu_deadlines_from_fixture_amounts(engine, srinu):
    dl = by(engine.evaluate(srinu), "deadlines")
    # 5 fixture working days from Thu Dec 31: Jan 1, 2, 4, 5, 6
    assert dl["idrc_filing"]["due"] == "2027-01-06"
    assert dl["idrc_filing"]["anchor_date"] == "2026-12-31"
    # 10 fixture calendar days -> Sun Jan 10 -> rolled to Mon Jan 11
    assert dl["immediate_dispute_window"]["rolled_from"] == "2027-01-10"
    assert dl["immediate_dispute_window"]["due"] == "2027-01-11"
    assert dl["immediate_dispute_window"]["shown_beside"] == "idrc_filing"
    for later in ("idrc_acknowledgement", "idrc_action_report", "idrc_decision"):
        assert dl[later]["status"] == "not_computed"
        assert dl[later]["text"] == W.DEADLINE_STARTS_WHEN_FILED
    assert all(d["verify"] for d in dl.values())


def test_srinu_judgment_items_route_to_caseworker(engine, srinu):
    j = by(engine.evaluate(srinu), "judgment_items")
    assert set(j) == {"reason_specific", "due_enquiry", "human_approval"}
    assert all(x["result"] == W.NEEDS_REVIEW and x["for"] == "caseworker" for x in j.values())
    assert j["human_approval"]["offer"] == "s12_information_request"
    assert j["reason_specific"]["reason_text"] == "multiple customer complaints"


# -- notice timing ----------------------------------------------------------

def test_notice_dec24_block_dec31_no_mechanical_gap(engine, srinu):
    srinu["notice_datetime"] = c("2026-12-24T10:00:00+05:30")
    r = engine.evaluate(srinu)
    chk = by(r, "checks")
    assert chk["seven_day_notice"]["result"] == W.FOUND
    assert chk["seven_day_notice"]["interval_days"] == 7
    assert chk["reasons_within_24h"]["result"] == W.NOT_APPLICABLE
    dl = by(r, "deadlines")
    assert "immediate_dispute_window" not in dl
    # anchor is the earlier (notice) date -> safer deadline
    assert dl["idrc_filing"]["anchor_date"] == "2026-12-24"


def test_six_days_notice_is_not_found(engine, srinu):
    srinu["notice_datetime"] = c("2026-12-25T23:59:00+05:30")
    assert by(engine.evaluate(srinu), "checks")["seven_day_notice"]["result"] == W.NOT_FOUND


def test_uploaded_earlier_notice_counts_for_interval(engine, srinu):
    srinu["earlier_warning_reported"] = c("yes")
    srinu["earlier_notice_datetime"] = c("2026-12-20T09:00:00+05:30", "EV#2")
    chk = by(engine.evaluate(srinu), "checks")
    assert chk["earlier_notice"]["result"] == W.FOUND
    assert chk["seven_day_notice"]["result"] == W.FOUND
    assert "EV#2" in chk["seven_day_notice"]["source_evidence_ids"]


def test_earlier_notice_reported_but_not_uploaded_asks_rider(engine, srinu):
    srinu["earlier_warning_reported"] = c("yes")
    chk = by(engine.evaluate(srinu), "checks")
    assert chk["earlier_notice"]["result"] == W.ASK_RIDER
    assert chk["seven_day_notice"]["result"] == W.ASK_RIDER


def test_no_written_notice_at_all(engine, srinu):
    srinu["notice_present"] = c(False)
    del srinu["notice_datetime"]
    chk = by(engine.evaluate(srinu), "checks")
    assert chk["written_notice"]["result"] == W.NOT_FOUND
    assert chk["seven_day_notice"]["result"] == W.NOT_FOUND
    assert chk["reasons_within_24h"]["result"] == W.NOT_FOUND


# -- exceptions and reasons ---------------------------------------------------

def test_fraud_is_claimed_not_established(engine, srinu):
    srinu["claimed_exception"] = c("fraud")
    r = engine.evaluate(srinu)
    assert r["claimed_exception"]["status"] == "claimed"
    assert "does not treat this as established" in r["claimed_exception"]["text"]
    assert "claimed_exception" in by(r, "judgment_items")


@pytest.mark.parametrize("reasons_at,expected", [
    ("2027-01-01T17:40:00+05:30", W.FOUND),       # 20 h after block
    ("2027-01-01T21:40:00+05:30", W.FOUND),       # exactly 24 h
    ("2027-01-02T03:40:00+05:30", W.NOT_FOUND),   # 30 h after block
])
def test_reasons_within_24h_boundary(engine, srinu, reasons_at, expected):
    srinu["claimed_exception"] = c("fraud")
    srinu["reason_text"] = c("")
    srinu["reasons_datetime"] = c(reasons_at)
    assert by(engine.evaluate(srinu), "checks")["reasons_within_24h"]["result"] == expected


def test_fraud_no_reasons_at_all(engine, srinu):
    srinu["claimed_exception"] = c("fraud")
    del srinu["reason_text"]
    assert by(engine.evaluate(srinu), "checks")["reasons_within_24h"]["result"] == W.NOT_FOUND


# -- action types, language, gates -------------------------------------------

@pytest.mark.parametrize("action", ["fewer_orders", "payouts_held", "not_sure"])
def test_partial_restriction_needs_review(engine, srinu, action):
    srinu["action_type"] = c(action)
    j = by(engine.evaluate(srinu), "judgment_items")
    assert j["partial_restriction"]["action_type"] == action


def test_english_notice_to_hindi_rider_flags_language(engine, srinu):
    srinu["rider_languages"] = c(["hi"])
    chk = by(engine.evaluate(srinu), "checks")
    assert chk["notice_language"]["result"] == W.NOT_FOUND
    srinu["notice_language"] = c("hi")
    assert by(engine.evaluate(srinu), "checks")["notice_language"]["result"] == W.FOUND


def test_caseworker_language_override_keeps_engine_result(engine, srinu):
    ov = {"notice_language": {"result": W.FOUND, "by": "cw-1", "note": "Rider reads English well"}}
    chk = by(engine.evaluate(srinu, ov), "checks")["notice_language"]
    assert chk["result"] == W.FOUND and chk["engine_result"] == W.NOT_FOUND
    assert chk["override"]["by"] == "cw-1"


def test_override_not_allowed_on_mechanical_interval(engine, srinu):
    with pytest.raises(ValueError):
        engine.evaluate(srinu, {"seven_day_notice": {"result": W.FOUND, "by": "x", "note": "y"}})


def test_override_needs_author_and_note(engine, srinu):
    with pytest.raises(ValueError):
        engine.evaluate(srinu, {"notice_language": {"result": W.FOUND}})


@pytest.mark.parametrize("status", ["not_registered", "dont_know"])
def test_unregistered_rider_coverage_review(engine, srinu, status):
    srinu["registration_status"] = c(status)
    assert by(engine.evaluate(srinu), "gates")["board_registration"]["result"] == W.GATE_REVIEW


def test_idrc_not_confirmed_uses_fallback_target(engine, srinu):
    r = engine.evaluate(srinu)
    assert by(r, "gates")["idrc_confirmed"]["result"] == W.GATE_REVIEW
    assert r["filing_target"] == {"kind": "fallback", "label": "Fixture fallback target", "contact": None}


def test_idrc_confirmed_platform_targets_idrc(engine, srinu):
    srinu["platform"] = c("RideGo")
    r = engine.evaluate(srinu)
    assert r["filing_target"]["kind"] == "idrc"
    assert by(r, "gates")["idrc_confirmed"]["result"] == W.GATE_PASS


def test_unknown_platform_size_needs_review(engine, srinu):
    srinu["platform"] = c("someapp")
    assert by(engine.evaluate(srinu), "gates")["platform_size"]["result"] == W.GATE_REVIEW


def test_karnataka_case_does_not_apply(engine, srinu):
    srinu["work_state"] = c("KA")
    r = engine.evaluate(srinu)
    assert r["applies"] is False
    assert by(r, "gates")["jurisdiction"]["result_text"] == "Telangana rule pack does not apply"
    assert r["checks"] == [] and r["deadlines"] == []


# -- missing and unconfirmed facts ---------------------------------------------

def test_no_dates_no_deadlines(engine, srinu):
    for k in ("notice_datetime", "effective_datetime"):
        del srinu[k]
    r = engine.evaluate(srinu)
    assert all(d["status"] == "not_computed" for d in r["deadlines"])
    assert by(r, "checks")["seven_day_notice"]["result"] == W.WAITING


def test_unconfirmed_facts_are_ignored_and_listed(engine, srinu):
    srinu["effective_datetime"] = u("2026-12-31T21:40:00+05:30")
    r = engine.evaluate(srinu)
    assert "effective_datetime" in r["ignored_unconfirmed_facts"]
    assert by(r, "checks")["seven_day_notice"]["result"] == W.WAITING


def test_notice_uploaded_but_date_unconfirmed_waits(engine, srinu):
    srinu["notice_datetime"] = u("2026-12-31T21:40:00+05:30")
    chk = by(engine.evaluate(srinu), "checks")
    assert chk["written_notice"]["result"] == W.WAITING
    assert chk["seven_day_notice"]["result"] == W.WAITING


def test_naive_datetimes_are_read_as_ist(engine, srinu):
    srinu["notice_datetime"] = c("2026-12-24T23:30:00")
    srinu["effective_datetime"] = c("2026-12-31T00:10:00")
    assert by(engine.evaluate(srinu), "checks")["seven_day_notice"]["interval_days"] == 7


def test_utc_input_converted_to_ist_date(engine, srinu):
    # 19:00 UTC Dec 30 = 00:30 IST Dec 31
    srinu["effective_datetime"] = c("2026-12-30T19:00:00+00:00")
    srinu["notice_datetime"] = c("2026-12-30T19:00:00+00:00")
    assert by(engine.evaluate(srinu), "deadlines")["idrc_filing"]["anchor_date"] == "2026-12-31"


# -- after filing ----------------------------------------------------------------

def test_post_filing_deadlines(engine, srinu):
    srinu["filed_datetime"] = c("2027-01-11T11:00:00+05:30")
    dl = by(engine.evaluate(srinu), "deadlines")
    assert dl["idrc_acknowledgement"]["due"] == "2027-01-13"            # 2 working days
    assert dl["idrc_action_report"]["rolled_from"] == "2027-01-15"      # 4 days -> holiday C
    assert dl["idrc_action_report"]["due"] == "2027-01-16"
    assert dl["idrc_decision"]["due"] == "2027-01-20"                   # 9 days, Wednesday


def test_calendar_gap_is_flagged(engine, srinu):
    srinu["notice_datetime"] = c("2027-12-28T10:00:00+05:30")
    srinu["effective_datetime"] = c("2027-12-28T10:00:00+05:30")
    dl = by(engine.evaluate(srinu), "deadlines")["idrc_filing"]
    assert dl["calendar_verified"] is False and "2028" in dl["calendar_note"]


# -- determinism, rule pack, wording ------------------------------------------------

def test_deterministic(engine, srinu):
    a = json.dumps(engine.evaluate(srinu), sort_keys=True)
    b = json.dumps(engine.evaluate(srinu), sort_keys=True)
    assert a == b


def test_every_output_carries_citation_and_pack_version(engine, srinu):
    r = engine.evaluate(srinu)
    for section in ("gates", "checks", "judgment_items", "deadlines"):
        for item in r[section]:
            assert item["citation"] and item["rule_pack_version"] == "fixture"
            assert isinstance(item["verify"], bool)


def test_rule_citations_must_stay_verify_while_rules_unread(real_pack):
    import copy
    pack = copy.deepcopy(real_pack)
    pack["checks"][3]["verify"] = False   # reasons_within_24h cites Rule 8
    with pytest.raises(RulePackError):
        validate(pack)


def test_real_pack_flags_every_rule_level_item(real_pack):
    for section in ("gates", "checks", "judgment_items", "deadlines"):
        for item in real_pack[section]:
            if "Rule" in item["citation"]:
                assert item["verify"] is True, item["id"]


def test_unknown_check_id_in_pack_fails_loudly(fixture_pack, calendar, platforms, srinu):
    fixture_pack["checks"].append({"id": "mystery", "label": "x", "citation": "s.1", "verify": False})
    with pytest.raises(KeyError):
        Engine(fixture_pack, calendar, platforms).evaluate(srinu)


def test_bad_deadline_unit_rejected(real_pack):
    import copy
    pack = copy.deepcopy(real_pack)
    pack["deadlines"][0]["unit"] = "fortnights"
    with pytest.raises(RulePackError):
        validate(pack)


def test_default_engine_loads_bundled_data(srinu):
    r = Engine().evaluate(srinu)
    assert r["rule_pack"]["id"] == "tg-act21-2026"
    # bundled calendars are unverified, so every computed deadline says so
    assert all(not d["calendar_verified"] for d in r["deadlines"] if d["status"] == "computed")


def test_overridable_checks_are_marked(srinu):
    from hakku_rules.engine import evaluate
    checks = {c["id"]: c for c in evaluate(srinu)["checks"]}
    assert checks["notice_language"].get("overridable") is True
    assert "overridable" not in checks["seven_day_notice"]
