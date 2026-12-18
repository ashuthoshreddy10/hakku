"""Working-day calendar: weekly offs, gazetted holidays, deadline arithmetic.

Pure functions over dates. No clock reads: callers pass every date in.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import yaml

DATA_DIR = Path(__file__).parent / "data"
_WEEKDAYS = {"MON": 0, "TUE": 1, "WED": 2, "THU": 3, "FRI": 4, "SAT": 5, "SUN": 6}


@dataclass(frozen=True)
class Holiday:
    day: date
    name: str


@dataclass
class WorkCalendar:
    holidays: dict[date, str] = field(default_factory=dict)
    weekly_off: frozenset[int] = frozenset({6})
    second_saturday_off: bool = False
    # year -> verified flag; a year absent here has no holiday data at all.
    years: dict[int, bool] = field(default_factory=dict)

    # -- construction -----------------------------------------------------
    @classmethod
    def from_files(
        cls,
        calendar_paths: list[Path] | None = None,
        weekly_off: list[str] | None = None,
        second_saturday_off: bool = False,
    ) -> "WorkCalendar":
        if calendar_paths is None:
            calendar_paths = sorted((DATA_DIR / "calendars").glob("tg-*.yaml"))
        cal = cls(
            weekly_off=frozenset(_WEEKDAYS[d.upper()] for d in (weekly_off or ["SUN"])),
            second_saturday_off=second_saturday_off,
        )
        for path in calendar_paths:
            data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
            year = int(data["year"])
            cal.years[year] = bool(data.get("verified", False))
            for h in data.get("holidays") or []:
                d = h["date"] if isinstance(h["date"], date) else date.fromisoformat(str(h["date"]))
                if d.year != year:
                    raise ValueError(f"{path}: holiday {d} outside year {year}")
                cal.holidays[d] = h["name"]
        return cal

    # -- queries ----------------------------------------------------------
    def is_second_saturday(self, d: date) -> bool:
        return d.weekday() == 5 and 8 <= d.day <= 14

    def non_working_reason(self, d: date) -> str | None:
        if d in self.holidays:
            return self.holidays[d]
        if d.weekday() in self.weekly_off:
            return "weekly off (" + d.strftime("%A") + ")"
        if self.second_saturday_off and self.is_second_saturday(d):
            return "second Saturday"
        return None

    def is_working_day(self, d: date) -> bool:
        return self.non_working_reason(d) is None

    def coverage(self, start: date, end: date) -> dict:
        """Whether holiday data for every year in [start, end] is loaded and verified."""
        years = range(min(start, end).year, max(start, end).year + 1)
        missing = [y for y in years if y not in self.years]
        unverified = [y for y in years if y in self.years and not self.years[y]]
        return {
            "complete": not missing,
            "verified": not missing and not unverified,
            "missing_years": missing,
            "unverified_years": unverified,
        }

    # -- arithmetic -------------------------------------------------------
    def add_working_days(self, anchor: date, n: int) -> date:
        """The n-th working day AFTER anchor (anchor itself is day 0)."""
        if n < 1:
            raise ValueError("n must be >= 1")
        d, counted = anchor, 0
        while counted < n:
            d += timedelta(days=1)
            if self.is_working_day(d):
                counted += 1
        return d

    def next_working_day_on_or_after(self, d: date) -> date:
        while not self.is_working_day(d):
            d += timedelta(days=1)
        return d

    def add_calendar_days(self, anchor: date, n: int, roll_forward: bool) -> tuple[date, date | None, str | None]:
        """Return (due, rolled_from, reason). rolled_from is set only if the date moved."""
        raw = anchor + timedelta(days=n)
        if not roll_forward:
            return raw, None, None
        reason = self.non_working_reason(raw)
        if reason is None:
            return raw, None, None
        return self.next_working_day_on_or_after(raw), raw, reason


def load_default_calendar() -> WorkCalendar:
    cfg = yaml.safe_load((DATA_DIR / "config" / "platforms.yaml").read_text(encoding="utf-8"))
    return WorkCalendar.from_files(
        weekly_off=cfg.get("weekly_off", ["SUN"]),
        second_saturday_off=bool(cfg.get("second_saturday_off", False)),
    )
