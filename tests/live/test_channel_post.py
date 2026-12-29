"""Справжні пости в ТЕСТОВИЙ канал: uv run pytest -m live"""

from io import BytesIO
from pathlib import Path

import httpx
import pytest
from PIL import Image
from telegram import Bot, LinkPreviewOptions
from telegram.error import BadRequest

from ogn.article import USER_AGENT, ArticleChecker, load_image
from ogn.collector import parse_feed
from ogn.config import ConfigError, parse_secrets, read_env
from ogn.content_filter import ContentFilter
from ogn.images import to_jpeg
from ogn.post import render_post


@pytest.mark.live
async def test_post(store, add, cfg):
    try:
        secrets = parse_secrets(read_env(Path(".env")))
    except ConfigError as e:
        pytest.skip(str(e))
    async with Bot(secrets.bot_token) as bot:
        chat = await bot.get_chat(secrets.channel_id)
        if (chat.username or "").lower() == "onlygnua":
            pytest.fail("Це справжній канал. Укажіть у CHANNEL_ID тестовий.")
        news = store.get(add(title="Перевірка «вигляду» <поста> & розмітки", link="https://t.me/onlygnua"))
        store.set_note(news.id, "Це тестовий пост, його можна видалити.")
        message = await bot.send_message(
            chat_id=secrets.channel_id,
            text=render_post(store.get(news.id), cfg.rubric("people")),
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
    assert message.text.startswith("💡 Перевірка «вигляду» <поста> & розмітки")
    assert message.text.endswith("Читати: ШоТам\n#люди")


@pytest.mark.live
@pytest.mark.parametrize("source_id", ["lb_culture", "kunsht"], ids=["jpeg", "webp"])
async def test_post_with_image(store, add, cfg, clock, source_id):
    """Чи приймає Telegram картинки джерел як фото, зокрема WebP (research.md R5a)."""
    try:
        secrets = parse_secrets(read_env(Path(".env")))
    except ConfigError as e:
        pytest.skip(str(e))
    source = next(s for s in cfg.sources if s.id == source_id)
    async with (
        Bot(secrets.bot_token) as bot,
        httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client,
    ):
        chat = await bot.get_chat(secrets.channel_id)
        if (chat.username or "").lower() == "onlygnua":
            pytest.fail("Це справжній канал. Укажіть у CHANNEL_ID тестовий.")
        entry = parse_feed((await client.get(source.url)).content, clock())[0]
        url = entry.image or (await ArticleChecker(client, ContentFilter(cfg.rules)).check(entry.link)).image
        news = store.get(add(title="Перевірка картинки", link=entry.link, source_name=source.name))
        text = render_post(news, cfg.rubric("people"))
        shown = await bot.send_photo(secrets.editor_id, await load_image(client, url), read_timeout=20)
        post = await bot.send_photo(secrets.channel_id, shown.photo[-1].file_id, caption=text, parse_mode="HTML")
    assert post.photo and post.caption.endswith("#люди")


@pytest.mark.live
async def test_avif():
    """AVIF або приймається як фото, або доходить після перетворення (002, research.md R5). Канал не змінюється."""
    try:
        secrets = parse_secrets(read_env(Path(".env")))
    except ConfigError as e:
        pytest.skip(str(e))
    out = BytesIO()
    Image.new("RGB", (1200, 675), "teal").save(out, "AVIF")
    async with Bot(secrets.bot_token) as bot:
        try:
            accepted = bool((await bot.send_photo(secrets.editor_id, out.getvalue(), caption="Перевірка AVIF")).photo)
        except BadRequest as e:
            print("Telegram відхилив AVIF:", e.message)
            accepted = False
        print("AVIF прийнято як фото:", accepted)
        shown = await bot.send_photo(secrets.editor_id, await to_jpeg(out.getvalue()), caption="Перевірка JPEG з AVIF")
    assert shown.photo
