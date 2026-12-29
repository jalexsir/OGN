"""Дні з життя каналу: підтвердження, мовчання, пауза, збої."""

import pytest
from telegram.error import TimedOut

from conftest import CHANNEL
from ogn.config import KYIV
from ogn.publisher import Publisher


@pytest.fixture
def live(bot, store, planner, cfg, clock, editor):
    """Проживає час похвилинно, як справжній процес."""
    publisher = Publisher(bot, CHANNEL, store, planner, cfg, clock, editor.notify)

    async def _live(until):
        from datetime import datetime, timedelta

        end = datetime.fromisoformat(until).replace(tzinfo=KYIV)
        while clock() < end:
            clock.now += timedelta(minutes=1)
            await editor.morning()
            await publisher.tick()

    return _live


def titles(bot):
    return [p.text.split("<b>")[1].split("</b>")[0] for p in bot.posts]


def news(*numbers):
    return [f"Добра новина {n}" for n in numbers]


async def test_confirmed_day(live, chat, bot, add):
    for _ in range(5):
        add()
    await live("2027-01-11 08:01")
    await chat.press("ok:2027-01-11:4")
    await live("2027-01-11 23:00")
    assert titles(bot) == news(1, 2, 3, 4)


async def test_silence_without_answer(live, bot, store, add):
    add(), add()
    await live("2027-01-12 07:59")
    assert bot.posts == [] and len(store.queue()) == 2


async def test_pause_in_the_middle_then_again_then_resume(live, chat, bot, add):
    for _ in range(5):
        add()
    await live("2027-01-11 08:01")
    await chat.press("ok:2027-01-11:4")
    await live("2027-01-11 14:00")
    assert titles(bot) == news(1, 2)

    await chat.write("Сьогодні пауза")
    await live("2027-01-12 08:01")
    assert titles(bot) == news(1, 2)
    assert "План на 12.01" in bot.chat[-1].text
    assert bot.chat[-1].text.index("Добра новина 3") < bot.chat[-1].text.index("Добра новина 4")

    await chat.press("ps:2027-01-12")
    await live("2027-01-13 08:01")
    assert len(bot.posts) == 2

    await chat.press("ok:2027-01-13:4")
    await live("2027-01-13 22:00")
    assert titles(bot) == news(1, 2, 3, 4, 5)


async def test_pause_before_morning_plan(live, chat, bot, add):
    add()
    await chat.write("Сьогодні пауза")
    shown = len(bot.chat)
    await live("2027-01-11 23:59")
    assert bot.posts == [] and len(bot.chat) == shown


async def test_early_resume_needs_new_confirmation(live, chat, bot, add):
    add(), add()
    await live("2027-01-11 08:01")
    await chat.press("ok:2027-01-11:4")
    await chat.press("ps:2027-01-11")
    await live("2027-01-11 10:00")
    await chat.press("go:2027-01-11")
    await live("2027-01-11 13:30")
    assert bot.posts == []
    await chat.press("ok:2027-01-11:4")
    await live("2027-01-11 23:00")
    assert titles(bot) == news(1, 2)


async def test_timeout_waits_for_editor(live, chat, bot, store, add):
    first = add()
    add()
    await live("2027-01-11 08:01")
    await chat.press("ok:2027-01-11:4")
    bot.fail = [TimedOut()]
    await live("2027-01-11 10:00")
    assert store.get(first).status == "uncertain" and "Перевірте канал" in "".join(m.text for m in bot.chat)
    await live("2027-01-11 14:00")
    assert titles(bot) == news(2)
    await chat.press(f"n:{first}")
    await live("2027-01-11 23:00")
    assert titles(bot) == news(2, 1)


async def test_eight_news(live, chat, bot, add):
    for _ in range(9):
        add()
    await live("2027-01-11 08:01")
    await chat.press("ok:2027-01-11:8")
    await live("2027-01-11 23:00")
    assert titles(bot) == news(*range(1, 9))


async def test_image_from_card_to_channel(live, chat, editor, bot, store, add):
    shown, removed = (add("pending", image_url="https://e.com/1.jpg") for _ in range(2))
    await editor.send_cards()
    await chat.press(f"i:{removed}:0")
    await chat.press(f"a:{shown}")
    await chat.press(f"a:{removed}")
    await live("2027-01-11 08:01")
    await chat.press("ok:2027-01-11:4")
    await live("2027-01-11 14:00")
    first, second = bot.posts
    assert first.sent_photo == store.get(shown).image_file_id
    assert not hasattr(second, "sent_photo") and store.get(removed).status == "published"


@pytest.mark.delayed
async def test_approved_news_comes_out_in_15_minutes(live, chat, bot, store, add):
    first, second, removed = add("sent"), add("sent"), add("sent")
    await chat.press(f"a:{first}")
    await chat.press(f"a:{removed}")
    await live("2027-01-11 07:03")
    await chat.press(f"a:{second}")
    await chat.press(f"d:{removed}")
    await live("2027-01-11 07:14")
    assert bot.posts == []
    await live("2027-01-11 07:15")
    assert titles(bot) == news(1)
    await live("2027-01-11 07:18")
    assert titles(bot) == news(1, 2)
    await live("2027-01-11 12:00")
    assert len(bot.posts) == 2 and not any("План на" in m.text for m in bot.chat)
    assert (store.get(first).posted_at - store.get(first).approved_at).total_seconds() == 15 * 60


@pytest.mark.delayed
async def test_pause_in_test_mode(live, chat, bot, add):
    await chat.press(f"a:{add('sent')}")
    await live("2027-01-11 07:10")
    await chat.write("Сьогодні пауза")
    await chat.press(f"a:{add('sent')}")
    await live("2027-01-11 10:00")
    assert bot.posts == []
    await chat.write("Продовжити")
    await live("2027-01-11 10:14")
    assert bot.posts == []
    await live("2027-01-11 10:16")
    assert titles(bot) == news(1, 2)


@pytest.mark.delayed
async def test_pause_ends_at_midnight_in_test_mode(live, chat, bot, add):
    add()
    await chat.write("Сьогодні пауза")
    await live("2027-01-12 00:10")
    assert bot.posts == []
    await live("2027-01-12 00:20")
    assert titles(bot) == news(1)


@pytest.mark.delayed
async def test_downtime_in_test_mode(live, chat, bot, clock, add):
    await chat.press(f"a:{add('sent')}")
    clock.at("2027-01-11 08:00")
    await live("2027-01-11 08:15")
    assert bot.posts == [] and "не вийшла вчасно" in "".join(m.text for m in bot.chat)
    await live("2027-01-11 09:00")
    assert titles(bot) == news(1)


@pytest.mark.delayed
async def test_long_queue_in_test_mode(live, bot, add):
    for _ in range(10):
        add()
    await live("2027-01-11 08:00")
    assert titles(bot) == news(*range(1, 11))
    assert not any("не вийшла вчасно" in m.text for m in bot.chat)


@pytest.mark.delayed
async def test_back_to_schedule(live, chat, bot, store, planner, cfg, clock, editor, add):
    from dataclasses import replace

    planner.apply_mode()
    add(), add()
    await live("2027-01-11 07:16")
    assert titles(bot) == news(1)
    scheduled = replace(cfg, test_delay_minutes=None)
    for part in (planner, editor):
        part._cfg = scheduled
    planner.apply_mode()
    await live("2027-01-11 12:00")
    assert titles(bot) == news(1) and "План на 11.01" in bot.chat[-1].text
    await chat.press("ok:2027-01-11:4")
    await live("2027-01-11 23:00")
    assert titles(bot) == news(1, 2)


@pytest.mark.delayed
async def test_image_found_later_reaches_channel(live, chat, editor, bot, store, add, pages):
    n = add("pending", link="https://e.com/old")
    await editor.send_cards()
    assert "без картинки: не вдалося завантажити" in bot.chat[-1].text
    await chat.press(f"a:{n}")
    planned = store.get(n).planned_at
    pages["https://e.com/old"] = "https://e.com/1.jpg"
    await chat.press(f"f:{n}")
    assert store.get(n).planned_at == planned
    await live("2027-01-11 07:15")
    assert [p.sent_photo for p in bot.posts] == [store.get(n).image_file_id]
