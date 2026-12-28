"""Вигляд поста в каналі (contracts/channel-post.md)."""

import html
import re

from ogn.config import Config, Rubric
from ogn.store import News

MAX_LENGTH = 4096
CAPTION_LIMIT = 1024
DESCRIPTION_LIMIT = 400
# Стрічки обривають опис на «[…]» або «...»; після «[…]» буває лише службовий рядок сайту.
_CUT_OFF = re.compile(r"\s*\[(?:…|\.\.\.)\].*$|\s*(?:…|\.\.\.)$", re.S)
# Кінець речення; ініціали та скорочення на зразок «р.», «ім.» ним не вважаються.
_SENTENCE_END = re.compile(r"(?<!\b\w)(?<!\bім)(?<!\bвул)(?<!\bсв)[.!?…]+[\"»”’)]*(?=\s+[^\sа-яіїєґa-z]|$)")


class PostTooLong(ValueError):
    pass


class NoDescription(ValueError):
    pass


def excerpt(summary: str) -> str:
    """Початок опису джерела: лише завершені речення, якщо це можливо."""
    text = _CUT_OFF.sub("", summary).strip()
    if not text or (text == summary.strip() and len(text) <= DESCRIPTION_LIMIT):
        return text
    ends = [m.end() for m in _SENTENCE_END.finditer(text) if m.end() <= DESCRIPTION_LIMIT]
    if ends:
        return text[: ends[-1]]
    if len(text) >= DESCRIPTION_LIMIT:
        text = text[: DESCRIPTION_LIMIT - 1].rsplit(" ", 1)[0]
    return text.rstrip(" ,;:—–-") + "…"


def description(news: News) -> str:
    """Текст під заголовком: слова редактора, а без них опис джерела."""
    return news.editor_note or excerpt(news.summary)


def visible_length(markup: str) -> int:
    """Довжина після розбору розмітки, у одиницях UTF-16, як рахує Telegram."""
    return len(html.unescape(re.sub(r"<[^>]+>", "", markup)).encode("utf-16-le")) // 2


def render_post(news: News, rubric: Rubric) -> str:
    body = description(news)
    if not body:
        raise NoDescription("немає опису")
    parts = [
        f"{rubric.emoji} <b>{html.escape(news.title)}</b>",
        html.escape(body),
        f'Читати: <a href="{html.escape(news.link)}">{html.escape(news.source_name)}</a>\n#{rubric.hashtag}',
    ]
    text = "\n\n".join(parts)
    if visible_length(text) > MAX_LENGTH:
        raise PostTooLong("пост довший за 4096 символів")
    return text


def fits_caption(text: str) -> bool:
    return visible_length(text) <= CAPTION_LIMIT


def post_image(news: News, cfg: Config, text: str) -> str | None:
    """Файл, який вийде з постом: лише показаний редакторові й дозволений (data-model.md)."""
    if news.image_off or not cfg.images_allowed(news.source_id) or not fits_caption(text):
        return None
    return news.image_file_id
