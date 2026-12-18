from datetime import date
from pathlib import Path

import pytest

from hakku_rules.workcal import WorkCalendar, load_default_calendar

FX = Path(__file__).parent / "fixtures" / "calendars"


def test_sunday_is_off_saturday_is_working(calendar):
    assert not calendar.is_working_day(date(2027, 1, 3))   # Sunday
    assert calendar.is_working_day(date(2027, 1, 2))       # Saturday


def test_holiday_is_off_with_name(calendar):
    assert calendar.non_working_reason(date(2027, 1, 14)) == "Fixture holiday B"


def test_add_working_days_skips_sunday_across_year_end(calendar):
    # Thu Dec 31 -> Fri 1, Sat 2, (Sun 3), Mon 4, Tue 5, Wed 6
    assert calendar.add_working_days(date(2026, 12, 31), 5) == date(2027, 1, 6)


def test_add_working_days_skips_consecutive_holidays(calendar):
    # Mon Jan 11 -> Tue 12, Wed 13, (Thu 14, Fri 15 holidays), Sat 16
    assert calendar.add_working_days(date(2027, 1, 11), 3) == date(2027, 1, 16)


def test_anchor_day_is_not_counted(calendar):
    assert calendar.add_working_days(date(2027, 1, 4), 1) == date(2027, 1, 5)


def test_anchor_on_holiday(calendar):
    assert calendar.add_working_days(date(2027, 1, 14), 1) == date(2027, 1, 16)


def test_second_saturday_option():
    cal = WorkCalendar.from_files(sorted(FX.glob("fx-*.yaml")), weekly_off=["SUN"], second_saturday_off=True)
    assert cal.is_second_saturday(date(2027, 1, 9))
    assert not cal.is_second_saturday(date(2027, 1, 2))
    # Thu Jan 7 -> Fri 8, (Sat 9 second Saturday, Sun 10), Mon 11
    assert cal.add_working_days(date(2027, 1, 7), 2) == date(2027, 1, 11)


def test_calendar_days_roll_forward_over_holidays(calendar):
    due, rolled_from, reason = calendar.add_calendar_days(date(2027, 1, 4), 10, roll_forward=True)
    assert rolled_from == date(2027, 1, 14)
    assert due == date(2027, 1, 16)
    assert reason == "Fixture holiday B"


def test_calendar_days_roll_forward_over_sunday(calendar):
    due, rolled_from, _ = calendar.add_calendar_days(date(2026, 12, 31), 3, roll_forward=True)
    assert (rolled_from, due) == (date(2027, 1, 3), date(2027, 1, 4))


def test_calendar_days_no_roll_when_working_day(calendar):
    assert calendar.add_calendar_days(date(2027, 1, 4), 1, roll_forward=True) == (date(2027, 1, 5), None, None)


def test_calendar_days_roll_disabled(calendar):
    assert calendar.add_calendar_days(date(2027, 1, 4), 10, roll_forward=False)[0] == date(2027, 1, 14)


def test_coverage_flags_missing_year(calendar):
    cov = calendar.coverage(date(2027, 12, 20), date(2028, 1, 10))
    assert not cov["complete"] and cov["missing_years"] == [2028]
    assert calendar.coverage(date(2026, 12, 31), date(2027, 1, 6))["verified"]


def test_zero_working_days_rejected(calendar):
    with pytest.raises(ValueError):
        calendar.add_working_days(date(2027, 1, 4), 0)


def test_holiday_outside_declared_year_rejected(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text("year: 2027\nverified: true\nholidays:\n  - {date: 2026-12-25, name: X}\n")
    with pytest.raises(ValueError):
        WorkCalendar.from_files([p])


def test_bundled_calendars_load_and_are_marked_unverified():
    cal = load_default_calendar()
    assert set(cal.years) >= {2026, 2027}
    assert cal.years[2026] is False and cal.years[2027] is False
