"""Текст статті зі сторінки джерела (research.md R5). Текст не зберігається."""

import asyncio
import logging
import re
from dataclasses import dataclass

import httpx
import trafilatura

from ogn.content_filter import ContentFilter

log = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; rss-reader)"
MAX_PAGE_BYTES = 5_000_000
MIN_TEXT = 80
# Посилання на інші новини й прохання про підтримку: вони не про цю статтю.
_ASIDE = re.compile(r"^\W*(нагада(ємо|єм)|читайте також|дивіться також|раніше (ми )?(писали|повідомлял\w*)|до теми|новини читомо є трекером)\b", re.I)


@dataclass(frozen=True)
class ArticleCheck:
    status: str
    terms: tuple[str, ...] = ()


UNAVAILABLE = ArticleCheck("unavailable")


def extract_text(page: str) -> str:
    text = trafilatura.extract(page, include_comments=False) or ""
    return "\n".join(line for line in text.splitlines() if line.strip() and not _ASIDE.match(line))


async def fetch_limited(client: httpx.AsyncClient, url: str, limit: int) -> tuple[bytes, str | None]:
    async with client.stream("GET", url) as response:
        response.raise_for_status()
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > limit:
                raise ValueError("відповідь завелика")
        return bytes(body), response.charset_encoding


class ArticleChecker:
    def __init__(self, client: httpx.AsyncClient, content_filter: ContentFilter, *, timeout: float = 30) -> None:
        self._client = client
        self._filter = content_filter
        self._timeout = timeout
        self._slots = asyncio.Semaphore(2)

    async def check(self, url: str) -> ArticleCheck:
        async with self._slots:
            try:
                async with asyncio.timeout(self._timeout):
                    body, charset = await fetch_limited(self._client, url, MAX_PAGE_BYTES)
                    try:
                        page = body.decode(charset or "utf-8", errors="replace")
                    except LookupError:
                        page = body.decode("utf-8", errors="replace")
                    text = await asyncio.to_thread(extract_text, page)
            except Exception as e:  # будь-яка вада сторінки — привід перевірити вручну
                log.warning("Статтю не прочитано: %s (%s)", url, type(e).__name__)
                return UNAVAILABLE
        terms = self._filter.black_terms(text)
        if terms:
            return ArticleCheck("warning", terms)
        return ArticleCheck("clean") if len(text) >= MIN_TEXT else UNAVAILABLE
