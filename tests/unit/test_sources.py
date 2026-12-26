from datetime import timedelta

from test_collector import A, make, site  # noqa: F401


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
