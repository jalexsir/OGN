import sqlite3
from datetime import UTC, date, datetime, timedelta

import pytest

from ogn.store import SCHEMA, NewItem, Store, link_key

DAY = date(2027, 1, 11)


@pytest.mark.parametrize(
    "other",
    [
        "http://example.com/a",
        "https://www.example.com/a/",
        "https://EXAMPLE.com/a#top",
        "https://example.com/a?utm_source=rss&fbclid=1",
    ],
)
def test_same_link(other):
    assert link_key(other) == link_key("https://example.com/a")


def test_meaningful_query_is_kept():
    assert link_key("https://example.com/?p=1") != link_key("https://example.com/?p=2")


def test_duplicate_is_not_added(store, add, clock):
    add(link="https://example.com/a")
    item = NewItem("https://www.example.com/a/", "x", "X", "Інша", article_check="clean", rubric="people")
    assert store.add(item, clock()) is None
    assert store.known("https://example.com/a?utm_medium=x")


@pytest.mark.parametrize(
    "bad",
    [
        dict(link="ftp://example.com"),
        dict(title="  "),
        dict(status="filtered", article_check=None),
        dict(status="невідомо"),
        dict(article_check=None),
        dict(rubric=None),
    ],
)
def test_database_refuses_bad_rows(store, clock, bad):
    good = dict(link="https://e.com/1", source_id="s", source_name="S", title="Т", article_check="clean", rubric="people")
    with pytest.raises(sqlite3.IntegrityError):
        store.add(NewItem(**good | bad), clock())


def test_decisions_work_once(store, add):
    a, b = add("sent"), add("sent")
    assert store.approve(a) and not store.approve(a) and not store.reject(a)
    assert store.reject(b) and not store.approve(b)
    assert [n.id for n in store.queue()] == [a]
    assert store.remove_from_queue(a) and not store.remove_from_queue(a)


def test_queue_keeps_approval_order(store, add):
    first, second = add("sent"), add("sent")
    store.approve(second)
    store.approve(first)
    assert [n.id for n in store.queue()] == [second, first]


def test_note_limit(store, add):
    n = add("sent")
    assert store.set_note(n, "я" * 500)
    with pytest.raises(sqlite3.IntegrityError):
        store.set_note(n, "я" * 501)


def _confirmed(store, news_id, clock):
    store.propose(DAY, 4)
    assert store.confirm(DAY, 4, {news_id: clock()})


def test_publishing_transitions(store, add, clock):
    a = add()
    assert not store.begin_publishing(a, DAY)
    _confirmed(store, a, clock)
    assert store.begin_publishing(a, DAY) and not store.begin_publishing(a, DAY)
    assert not store.remove_from_queue(a)
    assert store.requeue(a, keep_time=True) and store.get(a).planned_at
    store.begin_publishing(a, DAY)
    assert store.mark_uncertain(a) and not store.mark_published(a, 5, clock())
    assert store.retry_uncertain(a) and store.get(a).planned_at is None
    store.assign(DAY, {a: clock()})
    store.begin_publishing(a, DAY)
    assert store.mark_published(a, 5, clock())
    assert store.get(a).channel_message_id == 5


def test_pause_blocks_publishing(store, add, clock):
    a = add()
    _confirmed(store, a, clock)
    assert store.pause(DAY, 4) and not store.pause(DAY, 4)
    assert store.get(a).planned_at is None
    store.assign(DAY, {a: clock()})
    assert store.get(a).planned_at is None and not store.begin_publishing(a, DAY)


def test_everything_survives_reopening(tmp_path, clock):
    path = tmp_path / "x.db"
    s = Store(path)
    n = s.add(NewItem("https://e.com/1", "s", "S", "Т", article_check="warning", article_terms=("воїн",), rubric="people"), clock())
    s.mark_sent(n, 7)
    s.approve(n)
    _confirmed(s, n, clock)
    s.begin_publishing(n, DAY)
    s.close()
    s = Store(path)
    assert s.get(n).status == "publishing" and s.get(n).article_terms == ("воїн",)
    s.recover_publishing()
    assert s.get(n).status == "uncertain"
    assert s.plan(DAY).status == "confirmed"
    s.close()


def test_source_state(store):
    t = datetime(2027, 1, 1, tzinfo=UTC)
    store.source_failed("s", t)
    store.source_failed("s", t + timedelta(hours=1))
    assert store.source("s").failing_since == t and not store.source("s").first_run_done
    store.mark_alerted("s")
    store.source_succeeded("s", t)
    state = store.source("s")
    assert state.first_run_done and state.failing_since is None and not state.alerted


def test_old_database_gets_image_fields(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(SCHEMA)
    old.execute(
        """INSERT INTO news (link, link_key, source_id, source_name, title, collected_at, status, article_check, rubric)
           VALUES ('https://e.com/1', 'e.com/1', 's', 'S', 'Т', '2027-01-01T00:00:00+00:00', 'sent', 'clean', 'people')"""
    )
    old.commit()
    old.close()
    for _ in range(2):
        store = Store(path)
        news = store.get(1)
        store.close()
        assert (news.title, news.image_url, news.image_file_id, news.image_off) == ("Т", None, None, False)


def test_image_can_be_switched_only_before_publication(store, add):
    n = add("sent", image_url="https://e.com/1.jpg")
    assert not store.set_image_off(n, True)  # редактор її ще не бачив
    store.set_image(n, "file")
    assert store.set_image_off(n, True) and store.get(n).image_off
    store.approve(n)
    assert store.set_image_off(n, False) and not store.get(n).image_off
    store.remove_from_queue(n)
    assert not store.set_image_off(n, True)
