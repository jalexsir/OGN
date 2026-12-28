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
