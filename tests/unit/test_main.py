from datetime import UTC, datetime

from ogn.__main__ import build
from ogn.config import KYIV, Secrets


async def test_application_is_wired(cfg, tmp_path):
    secrets = Secrets("123456:" + "a" * 35, 111, "@test_channel", tmp_path / "ogn.db")
    app = build(cfg, secrets)
    await app.post_init(app)
    jobs = {j.name: j.job.trigger for j in app.job_queue.jobs()}
    assert {"every_minute", "collect", "backup"} <= set(jobs)
    assert jobs["every_minute"].interval.total_seconds() == 60
    assert jobs["collect"].interval.total_seconds() == cfg.interval_minutes * 60
    after = datetime(2027, 1, 10, 12, tzinfo=UTC)
    assert f"{jobs['backup'].get_next_fire_time(None, after).astimezone(KYIV):%H:%M}" == "03:30"
    assert len(app.handlers[0]) == 2
    await app.post_shutdown(app)
