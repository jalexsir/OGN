from dataclasses import replace
from datetime import timedelta

import pytest

from ogn.sources import Sources
from ogn.store import Store
from test_collector import A, B, make, site  # noqa: F401


async def test_alert_once_after_a_day(make, store, site, clock):  # noqa: F811
    good = site.feeds["a.example"]
    site.feeds["a.example"] = None
    c = make(A)
    await c.collect()
    start = clock()
    clock.now += timedelta(hours=24)
    await c.collect()
    assert c.broken_sources() == []
    clock.now += timedelta(minutes=1)
    assert c.broken_sources() == [(A, start)]
    store.mark_alerted("a")
    await c.collect()
    assert c.broken_sources() == []

    site.feeds["a.example"] = good
    await c.collect()
    assert store.source("a").failing_since is None
    site.feeds["a.example"] = None
    await c.collect()
    clock.now += timedelta(hours=25)
    assert len(c.broken_sources()) == 1


@pytest.fixture
def pair(cfg, store):
    """«a» ввімкнено в налаштуваннях, «b» вимкнено."""
    return Sources(replace(cfg, sources=(A, replace(B, enabled=False))), store)


def ids(sources):
    return [s.id for s in sources.active]


def test_state_from_settings_and_choice(pair, store, clock):
    assert ids(pair) == ["a"] and [s.id for s in pair.all] == ["a", "b"]
    store.source_succeeded("a", clock())
    assert ids(pair) == ["a"]  # рядок є, вибору немає
    assert pair.switch(pair.find("b"), True) and pair.switch(pair.find("a"), False)
    assert ids(pair) == ["b"]
    assert pair.muted("a") and not pair.muted("b")


def test_unknown_source(pair):
    assert pair.find("c") is None and not pair.muted("c")


def test_repeated_switch_changes_nothing(pair, store, clock):
    a, b = pair.find("a"), pair.find("b")
    store.source_succeeded("a", clock())
    store.source_failed("a", clock())
    before = store.source("a")
    assert not pair.switch(a, True) and store.source("a") == before
    assert not pair.switch(b, False) and store.source("b").enabled is None


def test_return_starts_anew(pair, store, clock):
    a = pair.find("a")
    store.source_succeeded("a", clock())
    store.source_failed("a", clock())
    store.mark_alerted("a")
    assert pair.switch(a, False)
    assert store.source("a").first_run_done and store.source("a").alerted
    store.source_failed("a", clock())  # збір, розпочатий до вимкнення
    assert not pair.is_on(a)
    assert pair.switch(a, True)
    state = store.source("a")
    assert not state.first_run_done and state.failing_since is None and not state.alerted
    assert state.last_success_at == clock()


def test_choice_survives_restart(cfg, tmp_path):
    for expected in (["a"], ["b"]):
        store = Store(tmp_path / "s.db")
        sources = Sources(replace(cfg, sources=(A, replace(B, enabled=False))), store)
        assert ids(sources) == expected
        sources.switch(sources.find("a"), False), sources.switch(sources.find("b"), True)
        store.close()


async def test_no_alert_for_switched_off(make, store, site, clock):  # noqa: F811
    site.feeds["a.example"] = None
    c = make(A)
    await c.collect()
    store.switch_source("a", False, default=True)
    clock.now += timedelta(hours=25)
    assert c.broken_sources() == []
    store.switch_source("a", True, default=True)
    await c.collect()
    assert c.broken_sources() == []
    clock.now += timedelta(hours=25)
    assert len(c.broken_sources()) == 1
