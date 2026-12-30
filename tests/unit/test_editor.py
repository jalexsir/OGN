from datetime import timedelta

import pytest

from chat import buttons
from ogn.editor import PROMPT


async def test_card(editor, bot, store, add, clock):
    clock.at("2027-01-11 12:00")
    n = add("pending", title="А < Б", summary="Опис", article_check="warning", article_terms=("полеглих", "військових"))
    assert await editor.send_cards() == 1
    card = bot.chat[0]
    assert "А &lt; Б" in card.text and "Опис" in card.text and "дата невідома" in card.text
    assert "⚠️ у статті згадано: полеглих, військових" in card.text
    assert buttons(card) == {
        "✅ Публікувати": f"a:{n}", "❌ Відхилити": f"x:{n}", "Рубрика": f"m:{n}", "✍️ Додати текст": f"t:{n}",
        "🔄 Знайти картинку": f"f:{n}",
    }
    assert card.link_preview_options.is_disabled and not card.disable_notification
    assert store.get(n).status == "sent"
    assert await editor.send_cards() == 0


async def test_unreadable_article_and_night_silence(editor, bot, add, clock):
    clock.at("2027-01-11 23:00")
    add("pending", article_check="unavailable")
    await editor.send_cards()
    assert "не вдалося прочитати" in bot.chat[0].text and bot.chat[0].disable_notification


async def test_publish_and_reject(chat, store, bot, add):
    a, b = add("sent"), add("sent")
    assert await chat.press(f"a:{a}") == "Додано в чергу"
    assert "сьогодні о 09:00, якщо підтвердите план" in bot.edits[-1].text
    assert "У черзі" in await chat.press(f"a:{a}")
    assert await chat.press(f"x:{b}") == "Відхилено"
    assert "Відхилено" in await chat.press(f"a:{b}")
    assert [n.id for n in store.queue()] == [a]


async def test_old_news_without_description_needs_text(chat, store, bot, add):
    n = add("sent", summary="")
    assert "Немає опису" in await chat.press(f"a:{n}")
    assert store.get(n).status == "sent"
    await chat.press(f"t:{n}")
    await chat.write("Мій текст", reply_to=bot.chat[-1])
    assert await chat.press(f"a:{n}") == "Додано в чергу"


async def test_long_queue_warning(chat, bot, add):
    for _ in range(12):
        add()
    await chat.press(f"a:{add('sent')}")
    assert "вийде через 3 дн." in bot.edits[-1].text


async def test_rubric(chat, store, bot, add):
    n = add("sent")
    await chat.press(f"m:{n}")
    assert "✓ 💡 Історії людей" in buttons(bot.edits[-1])
    await chat.press(f"r:{n}:sport")
    assert store.get(n).rubric == "sport" and "🏆" in bot.edits[-1].text
    await chat.press(f"r:{n}:unknown")
    assert store.get(n).rubric == "sport"


async def test_note_only_as_reply(chat, store, bot, add):
    n = add("sent")
    await chat.press(f"t:{n}")
    prompt = bot.chat[-1]
    assert prompt.text.startswith(PROMPT.format(n))
    await chat.write("Просто текст")
    assert store.get(n).editor_note is None
    await chat.write("я" * 501, reply_to=prompt)
    assert store.get(n).editor_note is None and "Задовго" in bot.chat[-1].text
    await chat.write("Перший", reply_to=prompt)
    await chat.write("Другий", reply_to=prompt)
    assert store.get(n).editor_note == "Другий"


@pytest.mark.parametrize("data", ["", "a:", "a:1:2", "a:999", "q:1", "ok:2027-01-11:0", "ok:2027-13-99:4", "ps:x", "go:2020-01-01", "s:", "s:shotam", "s:shotam:2", "s:ШоТам:0"])
async def test_damaged_buttons(chat, store, add, data):
    n = add("sent")
    assert await chat.press(data)
    assert store.get(n).status == "sent" and store.plan(__import__("datetime").date(2027, 1, 11)) is None


async def test_stranger_gets_silence(chat, store, bot, add):
    n = add("sent")
    await chat.write("/start", user=5)
    await chat.write("Сьогодні пауза", user=5)
    await chat.press(f"a:{n}", user=5)
    assert bot.sent == [] and bot.edits == [] and chat.answers == []
    assert store.get(n).status == "sent"


@pytest.mark.parametrize("command", ["/start", "/plan", "/collect", "/pending", "/queue", "/filtered", "/status", "/sources", "/help@x_bot"])
async def test_commands_answer(chat, bot, add, clock, command):
    add("sent"), add(), add("filtered", filter_reason="Війна: «зсу»", article_check=None)
    clock.at("2027-01-11 08:00")
    await chat.write(command)
    assert bot.chat and "Такої команди" not in bot.chat[-1].text


async def test_filtered_shows_reason(chat, bot, add):
    add("filtered", filter_reason="Війна: «зсу»", article_check=None, title="Заголовок")
    await chat.write("/filtered")
    assert "Заголовок" in bot.chat[-1].text and "Війна: «зсу»" in bot.chat[-1].text


async def test_busy_collection(chat, bot, collector):
    collector.busy = True
    await chat.write("/collect")
    assert bot.chat[-1].text == "Збір уже триває."


async def test_messages_fit_telegram_limit(chat, bot, store, add, clock):
    long = "Дуже довгий заголовок " * 40
    for _ in range(30):
        add(title=long), add("filtered", filter_reason="Р" * 200, article_check=None, title=long)
    clock.at("2027-01-11 08:00")
    for command in ("/plan", "/queue", "/filtered"):
        await chat.write(command)
        from ogn.post import visible_length

        assert visible_length(bot.chat[-1].text) <= 4096


@pytest.mark.parametrize("text", ["Сьогодні пауза", "сьогодні  пауза!", "/pause", "/pause@ogn_bot"])
async def test_pause_phrases(chat, planner, text):
    await chat.write(text)
    assert planner.plan().status == "paused"


async def test_old_pause_does_not_stop_today(chat, planner, bot, clock):
    await chat.write("Сьогодні пауза", sent_at=clock() - timedelta(days=1))
    assert planner.plan() is None and "уже минула" in bot.chat[-1].text


async def test_plan_buttons(chat, editor, planner, store, bot, add, clock):
    ids = [add() for _ in range(6)]
    clock.at("2027-01-11 08:00")
    await editor.morning()
    await editor.morning()
    assert len(bot.chat) == 1
    offered = buttons(bot.chat[0])
    assert offered["✅ Публікуємо"] == "ok:2027-01-11:4"
    assert offered["Публікуємо до 6 новин"] == "ok:2027-01-11:6"
    await chat.press(f"d:{ids[0]}")
    assert store.get(ids[0]).status == "rejected"
    assert await chat.press("ok:2027-01-11:4") == "План підтверджено"
    assert await chat.press("ok:2027-01-11:4") == "Цей план уже не діє"
    assert store.get(ids[1]).planned_at and "Підтверджено" in bot.edits[-1].text
    clock.at("2027-01-12 08:00")
    assert await chat.press("ps:2027-01-11") == "Це план за інший день"


IMAGE = "https://e.com/1.jpg"


async def test_image_comes_before_card(editor, bot, store, add, images):
    n = add("pending", image_url=IMAGE)
    await editor.send_cards()
    photo, card = bot.chat
    assert photo.sent_photo == b"jpeg" and photo.disable_notification
    assert card.reply_parameters.message_id == photo.message_id
    assert "без картинки" not in card.text and buttons(card)["🖼 Без картинки"] == f"i:{n}:0"
    assert store.get(n).image_file_id == f"file-{photo.message_id}"
    images.clear()  # повторний показ не завантажує файл знову
    await editor._pending()
    assert bot.chat[2].sent_photo == store.get(n).image_file_id


@pytest.mark.parametrize(
    ("problem", "reason"),
    [
        ("none", "у статті її немає"),
        ("page", "не вдалося завантажити"),
        ("download", "не вдалося завантажити"),
        ("telegram", "Telegram не прийняв"),
        ("source", "вимкнено для джерела"),
    ],
)
async def test_card_without_image(editor, bot, store, add, images, pages, problem, reason):
    if problem == "none":
        pages["https://e.com/a"] = None
    n = add("pending", link="https://e.com/a", image_url=None if problem in ("none", "page") else IMAGE, source_id="вилучене" if problem == "source" else "shotam")
    if problem == "download":
        images.clear()
    bot.refuse_images = problem == "telegram"
    assert await editor.send_cards() == 1
    (card,) = bot.chat
    assert f"без картинки: {reason}" in card.text and not any("🖼" in b for b in buttons(card))
    assert ("🔄 Знайти картинку" in buttons(card)) == (problem != "source")
    assert store.get(n).image_file_id is None and store.get(n).status == "sent"


async def test_switch_image(chat, store, bot, add):
    n = add("sent")
    assert await chat.press(f"i:{n}:0") == "чекає рішення"  # картинки немає
    store.set_image(n, "file")
    assert await chat.press(f"i:{n}:0") == "Вийде без картинки"
    assert store.get(n).image_off and "без картинки: ви її прибрали" in bot.edits[-1].text
    await chat.press(f"a:{n}")
    assert await chat.press(buttons(bot.edits[-1])["🖼 Повернути картинку"]) == "Картинку повернуто"
    assert not store.get(n).image_off and store.get(n).status == "queued"
    await chat.press(f"d:{n}")
    assert "Відхилено" in await chat.press(f"i:{n}:0")
    assert await chat.press(f"i:{n}:2") == "Ця кнопка вже не діє"


async def test_long_caption_warning(editor, store, add):
    n = add("sent", title="я" * 1100)
    store.set_image(n, "file")
    assert "задовгий для підпису" in editor.card_text(store.get(n))


async def test_simultaneous_sending_shows_each_news_once(editor, bot, add):
    import asyncio

    add("pending", image_url=IMAGE), add("pending", image_url=IMAGE)
    release = asyncio.Event()

    async def slow(_):
        await release.wait()
        return b"jpeg"

    editor._load_image = slow
    both = asyncio.gather(editor.send_cards(), editor.send_cards())
    await asyncio.sleep(0)
    release.set()
    assert sorted(await both) == [0, 2]
    assert len([m for m in bot.chat if m.reply_markup]) == 2


async def test_rejected_image_is_reported(editor, bot, store, add):
    from ogn.publisher import Outcome

    await editor.notify(store.get(add()), Outcome.PUBLISHED, "без картинки, Telegram її відхилив: x")
    assert "✅" in bot.chat[0].text and "Telegram її відхилив" in bot.chat[0].text


@pytest.mark.delayed
async def test_test_mode_views(chat, editor, planner, bot, add, clock):
    n = add("sent")
    assert await chat.press(f"a:{n}") == "Додано в чергу"
    assert "🕒 У черзі: вийде о 07:15" in bot.edits[-1].text
    await chat.write("/queue")
    assert "вийде о 07:15" in bot.chat[-1].text
    await chat.write("/status")
    assert "🧪 Тестовий режим: 15 хв" in bot.chat[-1].text and "07:15" in bot.chat[-1].text
    await chat.write("/start")
    assert "🧪" in bot.chat[-1].text and "Публікуємо" not in bot.chat[-1].text
    await chat.write("/plan")
    plan = bot.chat[-1]
    assert "🧪 Тестовий режим: вихід через 15 хв після схвалення" in plan.text and "07:15 — Добра новина 1" in plan.text
    assert set(buttons(plan)) == {"Прибрати 07:15", "⏸ Сьогодні пауза"}
    assert await chat.press("ok:2027-01-11:4") == "Цей план уже не діє"

    await chat.press("ps:2027-01-11")
    assert bot.edits[-1].message_id == plan.message_id and "Сьогодні пауза" in bot.edits[-1].text
    assert "вийде після паузи" in editor.card_text(editor._store.get(n))
    assert await chat.press("go:2027-01-11") == "Паузу завершено"
    assert planner.forecast(n).when
    shown = len(bot.chat)
    clock.at("2027-01-11 08:00")
    await editor.morning()
    assert len(bot.chat) == shown


@pytest.mark.delayed
async def test_release_after_midnight_shows_date(chat, bot, add, clock):
    clock.at("2027-01-11 23:50")
    await chat.press(f"a:{add('sent')}")
    assert "вийде 12.01 о 00:05" in bot.edits[-1].text


@pytest.mark.delayed
async def test_missed_and_refused_name_new_time(editor, planner, bot, store, add):
    from ogn.publisher import Outcome

    n = add()
    planner.fill()
    for outcome in (Outcome.MISSED, Outcome.REFUSED):
        await editor.notify(store.get(n), outcome, "причина")
        assert "вийде о 07:15" in bot.chat[-1].text


def webp():
    from io import BytesIO

    from PIL import Image

    out = BytesIO()
    Image.new("RGB", (60, 40), "red").save(out, "WEBP")
    return out.getvalue()


@pytest.mark.parametrize("refusal", ["error", "document"])
async def test_refused_format_is_converted(editor, bot, store, add, images, refusal):
    images[IMAGE] = webp()
    (bot.refused_photos if refusal == "error" else bot.not_photos).append(images[IMAGE])
    n = add("pending", image_url=IMAGE)
    await editor.send_cards()
    *wrong, photo, card = bot.chat
    assert photo.sent_photo.startswith(b"\xff\xd8") and card.reply_parameters.message_id == photo.message_id
    assert bot.deleted == [m.message_id for m in wrong]
    assert store.get(n).image_file_id == f"file-{photo.message_id}" and "без картинки" not in card.text


async def test_old_file_is_loaded_again(editor, chat, bot, store, add):
    n = add("sent", image_url=IMAGE)
    store.set_image(n, "old-bot-file")
    bot.refused_photos = ["old-bot-file"]
    await chat.write("/pending")
    assert bot.chat[0].sent_photo == b"jpeg" and store.get(n).image_file_id == f"file-{bot.chat[0].message_id}"


async def test_unusable_old_file_is_forgotten(chat, bot, store, add, images):
    n = add("sent", image_url=IMAGE)
    store.set_image(n, "old-bot-file")
    bot.refused_photos = ["old-bot-file"]
    images.clear()
    await chat.write("/pending")
    assert store.get(n).image_file_id is None and "не вдалося завантажити" in bot.chat[0].text


async def test_pending_finds_image_of_old_news(chat, bot, store, add, pages):
    n = add("sent", link="https://e.com/old")
    pages["https://e.com/old"] = IMAGE
    await chat.write("/pending")
    assert bot.chat[0].sent_photo == b"jpeg" and store.get(n).image_file_id and store.get(n).image_url == IMAGE


async def test_find_button(chat, bot, store, add, pages):
    n = add("queued", link="https://e.com/old")
    assert await chat.press(f"f:{n}") == "Картинки немає: не вдалося завантажити"
    assert "не вдалося завантажити" in bot.edits[-1].text and bot.chat == []
    pages["https://e.com/old"] = IMAGE
    assert await chat.press(f"f:{n}") == "Картинку знайдено"
    photo, card = bot.chat
    assert photo.sent_photo == b"jpeg" and store.get(n).editor_message_id == card.message_id
    assert store.get(n).status == "queued" and store.get(n).image_issue is None
    assert "🔄 Знайти картинку" not in buttons(card)
    assert await chat.press(f"f:{n}") == "Картинка вже є"
    await chat.press(f"d:{n}")
    assert "Відхилено" in await chat.press(f"f:{n}")


async def test_slow_site_does_not_block_editor(editor, chat, store, add, monkeypatch):
    import asyncio

    async def hang(_):
        await asyncio.sleep(60)

    monkeypatch.setattr("ogn.editor.RETRY_TIMEOUT", 0.01)
    editor._load_image = hang
    n = add("sent", image_url=IMAGE)
    assert await chat.press(f"f:{n}") == "Картинки немає: не вдалося завантажити"


async def test_sources_list(chat, bot, store, sources, clock):
    store.source_failed("chytomo", clock())
    store.source_failed("kunsht", clock())
    sources.switch(sources.find("kunsht"), False)
    await chat.write("/sources")
    text = bot.chat[-1].text
    assert text.startswith("Джерела каналу: увімкнено 9 із 10\n\n✅ ШоТам\n✅ Рубрика\n")
    assert "⚠️ Читомо: не відповідає з 11.01 07:00" in text and "🚫 Куншт: вимкнено" in text
    assert text.count("⚠️") == 1
    keys = buttons(bot.chat[-1])
    assert len(keys) == 10
    assert keys["Вимкнути ШоТам"] == "s:shotam:0" and keys["Увімкнути Куншт"] == "s:kunsht:1"
    await chat.write("/start")
    assert "/sources" in bot.chat[-1].text


async def test_source_buttons(chat, bot, sources):
    shotam = sources.find("shotam")
    assert await chat.press("s:shotam:0", message_id=7) == "ШоТам: вимкнено"
    assert not sources.is_on(shotam)
    assert bot.edits[-1].message_id == 7 and "🚫 ШоТам: вимкнено" in bot.edits[-1].text
    assert buttons(bot.edits[-1])["Увімкнути ШоТам"] == "s:shotam:1"
    assert await chat.press("s:shotam:0") == "ШоТам: уже вимкнено"
    assert not sources.is_on(shotam) and len(bot.edits) == 2
    assert await chat.press("s:shotam:1") == "ШоТам: увімкнено, новини прийдуть з наступним збором"
    assert sources.is_on(shotam)
    assert await chat.press("s:shotam:1") == "ШоТам: уже ввімкнено"
    assert await chat.press("s:gone:0") == "Такого джерела вже немає" and len(bot.edits) == 5


async def test_failure_mark_is_reset_by_return(chat, bot, store, clock):
    store.source_failed("shotam", clock())
    await chat.press("s:shotam:0")
    assert "⚠️" not in bot.edits[-1].text
    await chat.press("s:shotam:1")
    assert "✅ ШоТам" in bot.edits[-1].text


async def test_stranger_does_not_manage_sources(chat, bot, sources):
    await chat.write("/sources", user=5)
    await chat.press("s:shotam:0", user=5)
    assert bot.sent == [] and bot.edits == [] and chat.answers == []
    assert sources.is_on(sources.find("shotam"))


async def test_all_sources_off(chat, bot, sources):
    for s in sources.all:
        await chat.press(f"s:{s.id}:0")
    assert "увімкнено 0 із 10" in bot.edits[-1].text
    assert "⚠️ Усі джерела вимкнено: нових новин не буде." in bot.edits[-1].text
    await chat.write("/collect")
    assert [m.text for m in bot.chat] == ["Усі джерела вимкнено, збирати немає звідки. Увімкнути: /sources"]


async def test_counts_without_switched_off(chat, bot, store, add):
    add("pending"), add("pending", source_id="kunsht")
    await chat.press("s:kunsht:0")
    await chat.write("/pending")
    assert "Ще не показано: 1." in bot.chat[-1].text
    await chat.write("/collect")
    assert "Показано: 1. Чекають показу: 0." in bot.chat[-1].text and store.count("pending") == 1
    await chat.write("/status")
    assert "Джерел увімкнено: 9 із 10" in bot.chat[-1].text


async def test_approved_news_stay(chat, editor, store, add):
    n = add(image_url=IMAGE)
    store.set_image(n, "file")
    before, card = store.get(n), editor.card_text(store.get(n))
    await chat.press("s:shotam:0")
    assert store.get(n) == before and editor.card_text(before) == card


async def test_thirty_sources_fit(bot, store, cfg, planner, collector, clock):
    from dataclasses import replace

    from ogn.editor import Editor
    from ogn.sources import Sources

    many = tuple(replace(cfg.sources[0], id=f"{i:040}", name="Довга <назва> " * 20) for i in range(30))
    big = replace(cfg, sources=many)
    for s in many:
        store.source_failed(s.id, clock())
    await Editor(bot, 111, "@c", store, big, Sources(big, store), planner, collector, clock, None, None)._sources_command()
    message = bot.chat[-1]
    rows = message.reply_markup.inline_keyboard
    assert len(message.text) <= 4096 and sum(map(len, rows)) == 30
    assert all(len(b.callback_data.encode()) <= 64 for row in rows for b in row)


async def test_source_switched_off_between_cards(editor, bot, store, sources, add):
    first, second = add("pending"), add("pending")
    say = editor._say

    async def say_and_switch(*args, **kwargs):
        sources.switch(sources.find("shotam"), False)
        return await say(*args, **kwargs)

    editor._say = say_and_switch
    assert await editor.send_cards() == 1
    assert (store.get(first).status, store.get(second).status) == ("sent", "pending")
    assert len(bot.chat) == 1


async def test_source_switched_off_while_image_loads(editor, bot, store, sources, add):
    n = add("pending", image_url=IMAGE)
    other = add("pending", source_id="kunsht")

    async def load(_):
        sources.switch(sources.find("shotam"), False)
        return b"jpeg"

    editor._load_image = load
    assert await editor.send_cards() == 1
    picture, card = bot.chat
    assert bot.deleted == [picture.message_id]
    assert store.get(n).status == "pending" and store.get(other).editor_message_id == card.message_id
