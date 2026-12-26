"""Вигляд поста в каналі (contracts/channel-post.md)."""

import html
import re

from ogn.config import Rubric
from ogn.store import News

MAX_LENGTH = 4096


class PostTooLong(ValueError):
    pass


def visible_length(markup: str) -> int:
    """Довжина після розбору розмітки, у одиницях UTF-16, як рахує Telegram."""
    return len(html.unescape(re.sub(r"<[^>]+>", "", markup)).encode("utf-16-le")) // 2


def render_post(news: News, rubric: Rubric) -> str:
    parts = [f"{rubric.emoji} <b>{html.escape(news.title)}</b>"]
    if news.editor_note:
        parts.append(html.escape(news.editor_note))
    parts.append(
        f'Читати: <a href="{html.escape(news.link)}">{html.escape(news.source_name)}</a>\n#{rubric.hashtag}'
    )
    text = "\n\n".join(parts)
    if visible_length(text) > MAX_LENGTH:
        raise PostTooLong("пост довший за 4096 символів")
    return text
