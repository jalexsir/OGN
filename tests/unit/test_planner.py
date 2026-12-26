from datetime import date, timedelta
from itertools import pairwise

import pytest

from ogn.config import KYIV
from ogn.planner import day_grid, free_times


def hours(times):
    return [f"{t.astimezone(KYIV):%H:%M}" for t in times]


def test_base_grid(cfg):
    assert [f"{t:%H:%M}" for t in day_grid(cfg, 4)] == ["09:00", "13:00", "17:00", "21:00"]


@pytest.mark.parametrize("limit", [5, 6, 7, 8])
def test_extended_grid(cfg, limit):
    grid = [t.hour * 60 + t.minute for t in day_grid(cfg, limit)]
    assert len(grid) == limit and grid[0] == 540 and grid[-1] == 1290
    assert all(b - a >= 90 for a, b in pairwise(grid))


def test_extended_keeps_gap_from_published(cfg, clock):
    clock.at("2027-01-11 13:30")
    taken = [clock() - timedelta(minutes=30)]
    free = free_times(cfg, date(2027, 1, 11), 8, clock(), taken)
    assert free and all(t - taken[0] >= timedelta(minutes=90) for t in free)


def test_five_news_leave_one_for_tomorrow(planner, store, add, clock):
    ids = [add() for _ in range(5)]
    clock.at("2027-01-11 08:00")
    assert planner.propose_if_due()
    assert planner.confirm(planner.today(), 4)
    assert hours(store.planned_times(planner.today())) == ["09:00", "13:00", "17:00", "21:00"]
    assert store.get(ids[4]).planned_at is None
    assert planner.forecast(ids[4]).days == 1


def test_plan_comes_once_and_not_too_early(planner, clock):
    clock.at("2027-01-11 07:59")
    assert planner.propose_if_due() is None
    clock.at("2027-01-11 08:00")
    assert planner.propose_if_due() and planner.propose_if_due() is None
    clock.at("2027-01-12 21:30")
    assert planner.propose_if_due() is None


def test_late_confirmation_skips_past_hours(planner, store, add, clock):
    add(), add(), add()
    clock.at("2027-01-11 14:00")
    planner.propose_if_due()
    planner.confirm(planner.today(), 4)
    assert hours(store.planned_times(planner.today())) == ["17:00", "21:00"]


def test_approved_during_day_takes_free_hour(planner, store, add, clock):
    clock.at("2027-01-11 08:00")
    planner.propose_if_due()
    planner.confirm(planner.today(), 4)
    clock.at("2027-01-11 10:00")
    n = add()
    planner.fill()
    assert hours([store.get(n).planned_at]) == ["13:00"]


def test_extended_day(planner, store, add, clock):
    for _ in range(12):
        add()
    clock.at("2027-01-11 08:00")
    planner.propose_if_due()
    assert planner.suggested_limit() == 8
    assert not planner.confirm(planner.today(), 9)
    assert planner.confirm(planner.today(), 8)
    assert len(store.planned_times(planner.today())) == 8


def test_forecast_days(planner, add, clock):
    ids = [add() for _ in range(9)]
    assert planner.forecast(ids[0]).needs_confirmation and planner.forecast(ids[0]).when
    assert [planner.forecast(i).days for i in ids] == [0] * 4 + [1] * 4 + [2]


def test_hours_survive_summer_time(cfg, clock):
    clock.at("2027-03-28 00:30")
    free = free_times(cfg, date(2027, 3, 28), 4, clock(), [])
    assert hours(free) == ["09:00", "13:00", "17:00", "21:00"]
    assert free[0].utcoffset() == timedelta(hours=3)


def test_old_plan_cannot_be_confirmed(planner, clock):
    clock.at("2027-01-11 08:00")
    planner.propose_if_due()
    old = planner.today()
    clock.at("2027-01-12 08:00")
    assert not planner.confirm(old, 4) and not planner.resume(old)
