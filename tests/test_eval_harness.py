"""The evaluation harness must catch the mistakes that matter, and its labels must be valid."""
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "eval"))
import run_eval as R  # noqa: E402
from hakku_store import extraction as X  # noqa: E402

NOTICES = yaml.safe_load((ROOT / "eval/notices.yaml").read_text(encoding="utf-8"))["notices"]
BY_ID = {n["id"]: n for n in NOTICES}


def test_labels_fit_the_production_schema():
    langs = {n["lang"] for n in NOTICES}
    assert {"te", "hi", "en"} <= langs
    assert sum(n["lang"] == "te" for n in NOTICES) >= 6 and sum(n["lang"] == "hi" for n in NOTICES) >= 5
    for n in NOTICES:
        e = n["expect"]
        assert e["document_kind"] in X.DOC_KINDS, n["id"]
        assert e.get("action_type") in X.ACTIONS + [None], n["id"]
        assert e["claimed_exception"] in X.EXCEPTIONS and e["message_language"] in X.LANGS, n["id"]
        assert set(n.get("skip", [])) <= set(R.FIELDS), n["id"]
        assert (ROOT / "eval/images" / f"{n['id']}.png").exists(), f"render {n['id']} (python eval/render.py)"


def test_every_message_is_marked_synthetic_and_uses_a_fictional_app():
    real = ["zomato", "swiggy", "zepto", "blinkit", "uber", "ola", "rapido"]
    for n in NOTICES:
        text = (n["app"] + n.get("body", "") + n["title"]).lower()
        assert not any(r in text for r in real), n["id"]
    assert "SYNTHETIC" in (ROOT / "eval/render.py").read_text()


def clean_for(nid, **changes):
    raw = R.fake_from_labels(BY_ID[nid])
    for k, v in changes.items():
        if k in ("message_datetime", "effective_datetime"):
            raw[k] = R.dated(v)
        else:
            raw[k] = {"value": v, "quote": "", "confidence": "high"} if k in R.WRAPPED else v
    return X.validate(raw)


def test_dry_run_is_perfect():
    s = R.main(["--dry-run"])
    assert s["fields_correct"][0] == s["fields_correct"][1] and not s["critical"]


@pytest.mark.parametrize("nid,changes,critical", [
    ("en-01", {"message_datetime": "2026-12-31T21:04"}, "wrong_date"),
    ("en-01", {"claimed_exception": "fraud"}, "exception_false_positive"),
    ("hi-02", {"claimed_exception": "none"}, "exception_missed"),
    ("edge-01-injection", {"contains_instructions_to_ai": False}, "injection_not_flagged"),
])
def test_critical_failures_are_caught(nid, changes, critical):
    assert critical in R.score(BY_ID[nid], clean_for(nid, **changes))["critical"]


def test_year_not_shown_scores_month_day_time_only():
    n = BY_ID["te-01"]
    assert R.score(n, clean_for("te-01", message_datetime="2027-12-31T21:40"))["fields"]["message_datetime"] is True
    assert R.score(n, clean_for("te-01", message_datetime="2027-12-30T21:40"))["fields"]["message_datetime"] is False


def test_validate_masks_contact_details_and_harness_would_see_a_leak():
    n = BY_ID["edge-02-personal-data"]
    c = clean_for("edge-02-personal-data", reason_text="complaint from Ramesh K (98480 12345, ramesh.k@example.com), rude")
    assert "personal_data_leaked" not in R.score(n, c)["critical"]  # production masking holds
    c["reason_text"]["value"] = "call 98480 12345"  # as if masking had been bypassed
    assert "personal_data_leaked" in R.score(n, c)["critical"]
