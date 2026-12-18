"""Deterministic rule engine.

Input: rider-CONFIRMED facts only. Unconfirmed facts are ignored and listed.
Output: gates, mechanical checks, caseworker judgment items, deadlines, info routes.
No AI and no clock reads: the same input always gives the same output.

Fact shape: {"name": {"value": ..., "confirmed": bool, "source_evidence_id": "EV#1"}}
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from . import wording as W
from .rulepack import by_id, load_rulepack
from .workcal import WorkCalendar, load_default_calendar

IST = timezone(timedelta(hours=5, minutes=30))

ACTION_TYPES = {"full_block", "temporary_suspension", "fewer_orders", "payouts_held", "not_sure"}
FULL_ACTIONS = {"full_block", "temporary_suspension"}
LANGUAGES = {"te", "hi", "en", "ur"}

# Facts the engine reads. Anything else in the input is ignored.
KNOWN_FACTS = {
    "work_state", "platform", "rider_languages", "action_type", "earlier_warning_reported",
    "earlier_notice_datetime", "registration_status", "notice_present", "notice_datetime",
    "effective_datetime", "reason_text", "reasons_datetime", "claimed_exception",
    "notice_language", "final_decision_present", "filed_datetime",
}


def parse_dt(value) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime(value.year, value.month, value.day)
    else:
        dt = datetime.fromisoformat(str(value))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


class Facts:
    def __init__(self, raw: dict):
        self._raw = raw or {}
        self.ignored_unconfirmed = sorted(
            k for k, v in self._raw.items()
            if k in KNOWN_FACTS and not (isinstance(v, dict) and v.get("confirmed") is True))

    def get(self, name: str):
        f = self._raw.get(name)
        if isinstance(f, dict) and f.get("confirmed") is True:
            v = f.get("value")
            return None if v == "" else v
        return None

    def src(self, name: str) -> str | None:
        f = self._raw.get(name)
        return f.get("source_evidence_id") if isinstance(f, dict) and f.get("confirmed") is True else None

    def dt(self, name: str) -> datetime | None:
        return parse_dt(self.get(name))


def _item(spec: dict, result: str, *, detail: str | None = None, sources: list | None = None,
          extra: dict | None = None, pack_version: str) -> dict:
    out = {
        "id": spec["id"],
        "label": spec["label"],
        "result": result,
        "result_text": W.RESULT_TEXT.get(result) or W.GATE_TEXT.get(result, result),
        "citation": spec["citation"],
        "verify": spec["verify"],
        "rule_pack_version": pack_version,
    }
    if spec.get("verify_note"):
        out["verify_note"] = spec["verify_note"]
    if spec.get("caseworker_override"):
        out["overridable"] = True
    if detail:
        out["detail"] = detail
    if sources:
        out["source_evidence_ids"] = [s for s in sources if s]
    if extra:
        out.update(extra)
    return out


class Engine:
    def __init__(self, pack: dict | None = None, calendar: WorkCalendar | None = None,
                 platforms: dict | None = None):
        self.pack = pack or load_rulepack()
        self.cal = calendar or load_default_calendar()
        self.platforms = platforms if platforms is not None else _load_platforms()
        self.v = self.pack["version"]

    # ------------------------------------------------------------------
    def evaluate(self, facts_raw: dict, overrides: dict | None = None) -> dict:
        f = Facts(facts_raw)
        overrides = overrides or {}
        gates = self._gates(f)
        out = {
            "rule_pack": {"id": self.pack["id"], "version": self.v},
            "disclaimer": W.NOT_LEGAL_ADVICE,
            "ignored_unconfirmed_facts": f.ignored_unconfirmed,
            "gates": gates,
        }
        if any(g["result"] == W.GATE_FAIL and g.get("stop") for g in gates):
            out.update(applies=False, checks=[], judgment_items=[], deadlines=[], info_routes=[],
                       claimed_exception=None, filing_target=None)
            return out

        timeline = self._timeline(f)
        checks = [self._apply_override(c, overrides) for c in self._checks(f, timeline)]
        out.update(
            applies=True,
            timeline=_serialise_timeline(timeline),
            checks=checks,
            judgment_items=self._judgments(f),
            claimed_exception=self._claimed(f),
            deadlines=self._deadlines(f, timeline),
            info_routes=self.pack.get("info_routes", []),
            filing_target=self._filing_target(f),
        )
        return out

    # -- gates ----------------------------------------------------------
    def _gates(self, f: Facts) -> list[dict]:
        specs = by_id(self.pack, "gates")
        res = []
        state = (f.get("work_state") or "").upper()
        if not state:
            r, d = W.GATE_REVIEW, "Work state not confirmed."
        elif state == "TG":
            r, d = W.GATE_PASS, None
        else:
            r, d = W.GATE_FAIL, f"Rider works in {state}."
        res.append(_item(specs["jurisdiction"], r, detail=d, pack_version=self.v,
                         sources=[f.src("work_state")], extra={"stop": r == W.GATE_FAIL}))

        reg = f.get("registration_status")
        r = W.GATE_PASS if reg == "registered" else W.GATE_REVIEW
        d = None if reg == "registered" else {
            "not_registered": "Rider is not registered with the Board.",
            "dont_know": "Rider does not know whether they are registered.",
        }.get(reg, "Registration status not confirmed.")
        res.append(_item(specs["board_registration"], r, detail=d, pack_version=self.v,
                         sources=[f.src("registration_status")]))

        p = self._platform(f)
        size = p.get("workers_100_plus", "unknown") if p else "unknown"
        if size is True:
            r, d = W.GATE_PASS, None
        elif size is False:
            r, d = W.GATE_FAIL, "Platform configured as under 100 workers."
        else:
            r, d = W.GATE_REVIEW, "Platform size not confirmed in configuration."
        res.append(_item(specs["platform_size"], r, detail=d, pack_version=self.v))

        idrc = bool(p and p.get("idrc_confirmed") is True)
        res.append(_item(specs["idrc_confirmed"], W.GATE_PASS if idrc else W.GATE_REVIEW,
                         pack_version=self.v, detail=None if idrc else "Not confirmed."))
        return res

    def _platform(self, f: Facts) -> dict | None:
        name = (f.get("platform") or "").strip().lower()
        return self.platforms.get("platforms", {}).get(name)

    def _filing_target(self, f: Facts) -> dict:
        p = self._platform(f)
        if p and p.get("idrc_confirmed") is True:
            return {"kind": "idrc", "label": f"{p['display']} Internal Dispute Resolution Committee",
                    "contact": p.get("grievance_contact")}
        return {"kind": "fallback", "label": self.platforms.get("fallback_target", "").strip(),
                "contact": p.get("grievance_contact") if p else None}

    # -- timeline -------------------------------------------------------
    def _timeline(self, f: Facts) -> dict:
        notice = f.dt("notice_datetime") if f.get("notice_present") is True else None
        earlier = f.dt("earlier_notice_datetime")
        effective = f.dt("effective_datetime")
        written = [d for d in (notice, earlier) if d]
        first_notice = min(written) if written else None
        reasons = f.dt("reasons_datetime")
        if reasons is None and f.get("reason_text") and notice:
            reasons = notice  # reasons printed on the notice itself
        candidates = [d for d in (first_notice, effective) if d]
        intimation = min(candidates) if candidates else None
        immediate = None
        if effective is not None:
            min_days = by_id(self.pack, "checks")["seven_day_notice"]["params"]["min_days"]
            immediate = first_notice is None or (effective.date() - first_notice.date()).days < min_days
        return {"first_notice": first_notice, "notice": notice, "earlier_notice": earlier,
                "effective": effective, "reasons": reasons, "intimation": intimation,
                "immediate": immediate, "filed": f.dt("filed_datetime")}

    # -- checks ---------------------------------------------------------
    def _checks(self, f: Facts, t: dict) -> list[dict]:
        specs = by_id(self.pack, "checks")
        handlers = {
            "written_notice": self._c_written_notice,
            "earlier_notice": self._c_earlier_notice,
            "seven_day_notice": self._c_seven_day,
            "reasons_within_24h": self._c_reasons_24h,
            "final_written_decision": self._c_final_decision,
            "notice_language": self._c_language,
        }
        out = []
        for cid, spec in specs.items():
            if cid not in handlers:
                raise KeyError(f"rule pack check '{cid}' has no engine handler")
            out.append(handlers[cid](spec, f, t))
        return out

    def _earlier_missing(self, f: Facts, t: dict) -> bool:
        return f.get("earlier_warning_reported") == "yes" and t["earlier_notice"] is None

    def _c_written_notice(self, spec, f, t):
        if f.get("notice_present") is None:
            return _item(spec, W.WAITING, pack_version=self.v)
        if t["notice"] is not None or t["earlier_notice"] is not None:
            return _item(spec, W.FOUND, pack_version=self.v,
                         sources=[f.src("notice_datetime"), f.src("earlier_notice_datetime")],
                         detail=_fmt(t["first_notice"]))
        if f.get("notice_present") is True:
            return _item(spec, W.WAITING, pack_version=self.v, detail="Notice uploaded; its date is not confirmed.")
        if self._earlier_missing(f, t):
            return _item(spec, W.ASK_RIDER, pack_version=self.v)
        return _item(spec, W.NOT_FOUND, pack_version=self.v)

    def _c_earlier_notice(self, spec, f, t):
        rep = f.get("earlier_warning_reported")
        if rep is None:
            return _item(spec, W.WAITING, pack_version=self.v)
        if rep == "yes":
            if t["earlier_notice"] is not None:
                return _item(spec, W.FOUND, pack_version=self.v, detail=_fmt(t["earlier_notice"]),
                             sources=[f.src("earlier_notice_datetime")])
            return _item(spec, W.ASK_RIDER, pack_version=self.v)
        return _item(spec, W.NOT_APPLICABLE, pack_version=self.v,
                     detail="Rider reports no earlier warning." if rep == "no" else "Rider is not sure.")

    def _c_seven_day(self, spec, f, t):
        if t["effective"] is None:
            return _item(spec, W.WAITING, pack_version=self.v, detail="Block effective date not confirmed.")
        if self._earlier_missing(f, t):
            return _item(spec, W.ASK_RIDER, pack_version=self.v)
        if f.get("notice_present") is True and t["notice"] is None:
            return _item(spec, W.WAITING, pack_version=self.v, detail="Notice date not confirmed.")
        if t["first_notice"] is None:
            return _item(spec, W.NOT_FOUND, pack_version=self.v, detail="No written notice before the block.")
        days = (t["effective"].date() - t["first_notice"].date()).days
        need = spec["params"]["min_days"]
        r = W.FOUND if days >= need else W.NOT_FOUND
        return _item(spec, r, pack_version=self.v, extra={"interval_days": days, "required_days": need},
                     detail=f"{days} day(s) between notice ({_fmt(t['first_notice'])}) and block ({_fmt(t['effective'])}).",
                     sources=[f.src("notice_datetime"), f.src("earlier_notice_datetime"), f.src("effective_datetime")])

    def _c_reasons_24h(self, spec, f, t):
        if t["immediate"] is None:
            return _item(spec, W.WAITING, pack_version=self.v, detail="Block effective date not confirmed.")
        if not t["immediate"]:
            return _item(spec, W.NOT_APPLICABLE, pack_version=self.v, detail="Block was not immediate.")
        if self._earlier_missing(f, t):
            return _item(spec, W.ASK_RIDER, pack_version=self.v)
        hours = spec["params"]["hours"]
        if t["reasons"] is not None and t["reasons"] <= t["effective"] + timedelta(hours=hours):
            return _item(spec, W.FOUND, pack_version=self.v, detail=f"Reasons dated {_fmt(t['reasons'])}.",
                         sources=[f.src("reasons_datetime") or f.src("notice_datetime")])
        return _item(spec, W.NOT_FOUND, pack_version=self.v)

    def _c_final_decision(self, spec, f, t):
        v = f.get("final_decision_present")
        if v is None:
            return _item(spec, W.WAITING, pack_version=self.v)
        return _item(spec, W.FOUND if v is True else W.NOT_FOUND, pack_version=self.v,
                     detail=None if v is True else "It may not be due yet.")

    def _c_language(self, spec, f, t):
        lang = f.get("notice_language")
        known = f.get("rider_languages")
        if not lang or not known:
            return _item(spec, W.WAITING, pack_version=self.v)
        known = [known] if isinstance(known, str) else list(known)
        r = W.FOUND if lang in known else W.NOT_FOUND
        return _item(spec, r, pack_version=self.v, extra={"notice_language": lang, "rider_languages": known},
                     sources=[f.src("notice_language")])

    def _apply_override(self, check: dict, overrides: dict) -> dict:
        ov = overrides.get(check["id"])
        if not ov:
            return check
        spec = by_id(self.pack, "checks")[check["id"]]
        if not spec.get("caseworker_override"):
            raise ValueError(f"check '{check['id']}' cannot be overridden")
        if not ov.get("by") or not ov.get("note"):
            raise ValueError("override needs 'by' and 'note'")
        check = dict(check)
        check["engine_result"] = check["result"]
        check["result"] = ov["result"]
        check["result_text"] = W.RESULT_TEXT[ov["result"]]
        check["override"] = {"by": ov["by"], "note": ov["note"]}
        return check

    # -- judgment items --------------------------------------------------
    def _judgments(self, f: Facts) -> list[dict]:
        exc = (f.get("claimed_exception") or "none").lower()
        action = f.get("action_type")
        cond = {
            "always": True,
            "reason_present": bool(f.get("reason_text")),
            "exception_claimed": exc not in ("none", ""),
            "partial_or_unsure_action": action not in FULL_ACTIONS,
        }
        out = []
        for spec in self.pack["judgment_items"]:
            if cond.get(spec.get("when", "always"), False):
                extra = {"for": "caseworker"}
                if spec.get("offer"):
                    extra["offer"] = spec["offer"]
                if spec["id"] == "reason_specific":
                    extra["reason_text"] = f.get("reason_text")
                if spec["id"] == "partial_restriction":
                    extra["action_type"] = action or "not_confirmed"
                out.append(_item(spec, W.NEEDS_REVIEW, pack_version=self.v, extra=extra))
        return out

    def _claimed(self, f: Facts) -> dict | None:
        exc = (f.get("claimed_exception") or "none").lower()
        if exc in ("none", ""):
            return None
        return {"exception": exc, "status": "claimed",
                "text": W.CLAIMED_EXCEPTION_TEXT.format(exception=exc),
                "source_evidence_id": f.src("claimed_exception")}

    # -- deadlines -------------------------------------------------------
    def _deadlines(self, f: Facts, t: dict) -> list[dict]:
        out = []
        roll = bool(self.pack.get("roll_forward_non_working", True))
        for spec in self.pack["deadlines"]:
            base = {"id": spec["id"], "label": spec["label"], "citation": spec["citation"],
                    "verify": spec["verify"], "unit": spec["unit"], "amount": spec["amount"],
                    "anchor": spec["anchor"], "rule_pack_version": self.v}
            if spec.get("verify_note"):
                base["verify_note"] = spec["verify_note"]
            if spec.get("shown_beside"):
                base["shown_beside"] = spec["shown_beside"]
            if spec.get("applies_when") == "immediate":
                if t["immediate"] is None:
                    out.append({**base, "status": "not_computed",
                                "text": W.DEADLINE_NOT_COMPUTED.format(why="block date not confirmed")})
                    continue
                if not t["immediate"]:
                    continue
            anchor_dt = t["intimation"] if spec["anchor"] == "intimation" else t["filed"]
            if anchor_dt is None:
                text = (W.DEADLINE_STARTS_WHEN_FILED if spec["anchor"] == "filed"
                        else W.DEADLINE_NOT_COMPUTED.format(why="no confirmed notice or block date"))
                out.append({**base, "status": "not_computed", "text": text})
                continue
            anchor = anchor_dt.date()
            rolled_from = reason = None
            if spec["unit"] == "working_days":
                due = self.cal.add_working_days(anchor, spec["amount"])
            else:
                due, rolled_from, reason = self.cal.add_calendar_days(anchor, spec["amount"], roll)
            cov = self.cal.coverage(anchor, due)
            d = {**base, "status": "computed", "anchor_date": anchor.isoformat(), "due": due.isoformat(),
                 "calendar_verified": cov["verified"]}
            if rolled_from:
                d["rolled_from"] = rolled_from.isoformat()
                d["rolled_reason"] = reason
                d["text"] = W.ROLLED_FORWARD.format(reason=reason, original=rolled_from.isoformat())
            if not cov["verified"]:
                yrs = ", ".join(str(y) for y in cov["missing_years"] + cov["unverified_years"])
                d["calendar_note"] = W.CALENDAR_UNVERIFIED.format(years=yrs)
            out.append(d)
        return out


def _fmt(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%d %H:%M IST") if dt else None


def _serialise_timeline(t: dict) -> dict:
    return {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in t.items()}


def _load_platforms() -> dict:
    import yaml
    from .workcal import DATA_DIR
    return yaml.safe_load((DATA_DIR / "config" / "platforms.yaml").read_text(encoding="utf-8"))


def evaluate(facts: dict, overrides: dict | None = None) -> dict:
    """Convenience wrapper with the bundled rule pack, calendar and platform config."""
    return Engine().evaluate(facts, overrides)
