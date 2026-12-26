"""Один справжній пост у ТЕСТОВИЙ канал: uv run pytest -m live"""

from pathlib import Path

import pytest
from telegram import Bot, LinkPreviewOptions

from ogn.config import ConfigError, parse_secrets, read_env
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
