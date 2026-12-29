from datetime import timedelta

import httpx
import pytest
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut

from conftest import CHANNEL
from ogn.publisher import Outcome, Publisher


@pytest.fixture
def told():
    return []


@pytest.fixture
def publisher(bot, store, planner, cfg, clock, told):
    async def notify(news, outcome, detail):
        told.append((news.id, outcome))

    return Publisher(bot, CHANNEL, store, planner, cfg, clock, notify)


@pytest.fixture
def day(planner, clock):
    """Підтверджений день, о 09:00 настав перший вихід."""

    def _day():
        clock.at("2027-01-11 08:00")
        planner.propose_if_due()
        assert planner.confirm(planner.today(), 4)
        clock.at("2027-01-11 09:00")

    return _day


async def test_success(publisher, bot, store, add, day, told):
    n = add()
    day()
    await publisher.tick()
    await publisher.tick()
    assert len(bot.posts) == 1
    assert bot.posts[0].link_preview_options.is_disabled
    saved = store.get(n)
    assert (saved.status, saved.channel_message_id) == ("published", bot.posts[0].message_id)
    assert told == [(n, Outcome.PUBLISHED)]


async def test_nothing_before_time_or_without_confirmation(publisher, bot, planner, add, clock):
    add()
    clock.at("2027-01-11 08:00")
    planner.propose_if_due()
    clock.at("2027-01-11 09:00")
    await publisher.tick()
    assert bot.posts == []


def caused(error, cause):
    error.__cause__ = cause
    return error


@pytest.mark.parametrize("error", [TimedOut(), NetworkError("Bad Gateway"), caused(TimedOut(), httpx.ReadTimeout("x"))])
async def test_unknown_result_is_never_repeated(publisher, bot, store, add, day, told, error):
    n = add()
    day()
    bot.fail = [error]
    await publisher.tick()
    await publisher.tick()
    assert store.get(n).status == "uncertain" and bot.posts == []
    assert told == [(n, Outcome.UNCERTAIN)]


@pytest.mark.parametrize("error", [RetryAfter(30), caused(NetworkError("x"), httpx.ConnectError("x"))])
async def test_not_sent_is_repeated_within_grace(publisher, bot, store, add, day, clock, error):
    n = add()
    day()
    bot.fail = [error]
    await publisher.tick()
    assert store.get(n).status == "queued"
    clock.at("2027-01-11 09:01")
    await publisher.tick()
    assert store.get(n).status == "published" and len(bot.posts) == 1


@pytest.mark.parametrize("error", [Forbidden("bot was kicked"), BadRequest("Chat not found")])
async def test_refusal_keeps_place_in_queue(publisher, bot, store, add, day, told, error):
    first, second = add(), add()
    day()
    bot.fail = [error]
    await publisher.tick()
    assert [n.id for n in store.queue()] == [first, second]
    assert told == [(first, Outcome.REFUSED)] and bot.posts == []


async def test_bad_content_does_not_block_queue(publisher, bot, store, add, day, clock, told):
    bad, long, good = add(), add(title="я" * 5000), add()
    day()
    bot.fail = [BadRequest("Can't parse entities: x")]
    await publisher.tick()
    assert store.get(bad).status == "rejected"
    clock.at("2027-01-11 13:00")
    await publisher.tick()
    assert store.get(long).status == "rejected"
    clock.at("2027-01-11 17:00")
    await publisher.tick()
    assert store.get(good).status == "published"
    assert [o for _, o in told] == [Outcome.BAD_CONTENT, Outcome.BAD_CONTENT, Outcome.PUBLISHED]


async def test_missed_hour_is_not_caught_up(publisher, bot, store, add, day, clock, told):
    first, second = add(), add()
    day()
    clock.at("2027-01-11 09:06")
    await publisher.tick()
    assert bot.posts == [] and told == [(first, Outcome.MISSED)]
    assert [n.id for n in store.queue()] == [first, second]
    clock.at("2027-01-11 13:00")
    await publisher.tick()
    assert len(bot.posts) == 1


async def test_restart_while_publishing(publisher, bot, store, add, day):
    n = add()
    day()
    store.begin_publishing(n, __import__("datetime").date(2027, 1, 11))
    store.recover_publishing()
    await publisher.tick()
    assert store.get(n).status == "uncertain" and bot.posts == []


async def test_only_one_publication_at_a_time(publisher, bot, add, day):
    add()
    day()
    bot.on_channel_send = publisher.tick
    await publisher.tick()
    assert len(bot.posts) == 1


@pytest.fixture
def pictured(store, add):
    def _pictured(**fields):
        n = add(**fields)
        store.set_image(n, "file")
        return n

    return _pictured


async def test_post_with_image(publisher, bot, store, pictured, day, told):
    n = pictured()
    day()
    await publisher.tick()
    assert bot.posts[0].sent_photo == "file" and "Добра новина" in bot.posts[0].text
    assert store.get(n).channel_message_id == bot.posts[0].message_id and told == [(n, Outcome.PUBLISHED)]


async def test_text_post_when_image_is_off_or_caption_is_long(publisher, bot, store, pictured, day, clock):
    store.set_image_off(pictured(), True)
    pictured(title="я" * 1100)
    day()
    await publisher.tick()
    clock.at("2027-01-11 13:00")
    await publisher.tick()
    assert len(bot.posts) == 2 and not any(hasattr(p, "sent_photo") for p in bot.posts)


async def test_rejected_image_gives_one_text_post(publisher, bot, store, pictured, day, told):
    n = pictured()
    day()
    bot.fail_photo = [BadRequest("wrong file identifier")]
    await publisher.tick()
    await publisher.tick()
    assert len(bot.posts) == 1 and not hasattr(bot.posts[0], "sent_photo")
    assert store.get(n).status == "published" and told == [(n, Outcome.PUBLISHED)]


@pytest.mark.parametrize(
    ("error", "status"), [(TimedOut(), "uncertain"), (Forbidden("kicked"), "queued"), (RetryAfter(30), "queued")]
)
async def test_other_photo_errors_do_not_send_text(publisher, bot, store, pictured, day, error, status):
    n = pictured()
    day()
    bot.fail_photo = [error]
    await publisher.tick()
    assert bot.posts == [] and store.get(n).status == status


async def test_refused_after_rejected_image(publisher, bot, store, pictured, day, told):
    n = pictured()
    day()
    bot.fail_photo, bot.fail = [BadRequest("Chat not found")], [BadRequest("Chat not found")]
    await publisher.tick()
    assert store.get(n).status == "queued" and told == [(n, Outcome.REFUSED)]


@pytest.mark.delayed
async def test_refusal_in_test_mode_gets_new_time(publisher, bot, store, planner, add, clock, told):
    n = add()
    planner.fill()
    clock.at("2027-01-11 07:15")
    bot.fail = [Forbidden("kicked")]
    await publisher.tick()
    assert told == [(n, Outcome.REFUSED)] and store.get(n).planned_at == clock.now + timedelta(minutes=15)
    clock.at("2027-01-11 07:30")
    await publisher.tick()
    assert store.get(n).status == "published" and len(bot.posts) == 1
