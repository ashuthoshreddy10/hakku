"""Shared fixtures.

Until G.O.Ms.No.18 is read, tests check MECHANICS only. Deadline amounts are taken
from a fixture rule pack with deliberately non-legal values (5 working days, 10
calendar days, ...) so no test asserts a Rule-level legal value.
"""
import copy
from pathlib import Path

import pytest

from hakku_rules.engine import Engine
from hakku_rules.rulepack import load_rulepack
from hakku_rules.workcal import WorkCalendar

FX = Path(__file__).parent / "fixtures"

FIXTURE_AMOUNTS = {
    "idrc_filing": 5,
    "immediate_dispute_window": 10,
    "idrc_acknowledgement": 2,
    "idrc_action_report": 4,
    "idrc_decision": 9,
}


@pytest.fixture
def calendar():
    return WorkCalendar.from_files(sorted((FX / "calendars").glob("fx-*.yaml")), weekly_off=["SUN"])


@pytest.fixture
def real_pack():
    return load_rulepack()


@pytest.fixture
def fixture_pack(real_pack):
    pack = copy.deepcopy(real_pack)
    pack["version"] = "fixture"
    for d in pack["deadlines"]:
        d["amount"] = FIXTURE_AMOUNTS[d["id"]]
    return pack


@pytest.fixture
def platforms():
    return {
        "weekly_off": ["SUN"],
        "platforms": {
            "fooddash": {"display": "FoodDash", "workers_100_plus": True, "idrc_confirmed": False,
                         "grievance_contact": None},
            "ridego": {"display": "RideGo", "workers_100_plus": True, "idrc_confirmed": True,
                       "grievance_contact": "fixture-contact"},
        },
        "fallback_target": "Fixture fallback target",
    }


@pytest.fixture
def engine(fixture_pack, calendar, platforms):
    return Engine(pack=fixture_pack, calendar=calendar, platforms=platforms)


def c(value, src="EV#1"):
    """A rider-confirmed fact."""
    return {"value": value, "confirmed": True, "source_evidence_id": src}


def u(value):
    """An extracted but NOT confirmed fact."""
    return {"value": value, "confirmed": False, "source_evidence_id": "EV#9"}


@pytest.fixture
def srinu():
    """Dramatised demo case: immediate block, Dec 31 21:40, no earlier warning."""
    return {
        "work_state": c("TG"),
        "platform": c("fooddash"),
        "rider_languages": c(["te"]),
        "action_type": c("full_block"),
        "earlier_warning_reported": c("no"),
        "registration_status": c("registered"),
        "notice_present": c(True),
        "notice_datetime": c("2026-12-31T21:40:00+05:30"),
        "effective_datetime": c("2026-12-31T21:40:00+05:30"),
        "reason_text": c("multiple customer complaints"),
        "claimed_exception": c("none"),
        "notice_language": c("en"),
        "final_decision_present": c(False),
    }


@pytest.fixture
def mantle(monkeypatch):
    """Install a fake Bedrock Mantle endpoint (no network, no cost) and fake role credentials.
    Call it with FakeMantle's arguments; it returns the fake so a test can inspect the requests."""
    import bedrock
    from fake_mantle import FakeMantle, FakeSession
    monkeypatch.setattr(bedrock, "_session", FakeSession())
    monkeypatch.setattr(bedrock, "_sleep", lambda seconds: None)
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.delenv("MANTLE_REGION", raising=False)

    def install(*args, **kwargs):
        fake = FakeMantle(*args, **kwargs)
        monkeypatch.setattr(bedrock, "_transport", fake)
        return fake
    return install
