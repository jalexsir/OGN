"""Текст статті й головна картинка зі сторінки джерела (research.md R5, R5a). Текст не зберігається."""

import asyncio
import html
import logging
import re
from dataclasses import dataclass, replace
from urllib.parse import urljoin, urlsplit

import httpx
import trafilatura

from ogn.content_filter import ContentFilter

log = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; rss-reader)"
MAX_PAGE_BYTES = 5_000_000
MIN_TEXT = 80
MAX_IMAGE_BYTES = 10_000_000  # ліміт Telegram для фото
IMAGE_TIMEOUT = 20
_META = re.compile(r"<meta\b[^>]*>", re.I)
_ATTRIBUTE = re.compile(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
# Посилання на інші новини й прохання про підтримку: вони не про цю статтю.
_ASIDE = re.compile(r"^\W*(нагада(ємо|єм)|читайте також|дивіться також|раніше (ми )?(писали|повідомлял\w*)|до теми|новини читомо є трекером)\b", re.I)


@dataclass(frozen=True)
class ArticleCheck:
    status: str
    terms: tuple[str, ...] = ()
    image: str | None = None


UNAVAILABLE = ArticleCheck("unavailable")


def extract_text(page: str) -> str:
    text = trafilatura.extract(page, include_comments=False) or ""
    return "\n".join(line for line in text.splitlines() if line.strip() and not _ASIDE.match(line))


def web_address(value: str | None, base: str) -> str | None:
    """Повна адреса http(s) або None, якщо значення непридатне."""
    if not value or not value.strip():
        return None
    try:
        url = urljoin(base, value.strip())
        parts = urlsplit(url)
        return url if parts.scheme in ("http", "https") and parts.hostname else None
    except ValueError:
        return None


def main_image(page: str, base: str) -> str | None:
    """Адреса з og:image; картинки з тексту статті не розглядаються."""
    for tag in _META.findall(page):
        attrs = {name.lower(): html.unescape(a or b) for name, a, b in _ATTRIBUTE.findall(tag)}
        if (attrs.get("property") or attrs.get("name") or "").lower() in ("og:image", "og:image:url"):
            if url := web_address(attrs.get("content"), base):
                return url
    return None


async def fetch_limited(client: httpx.AsyncClient, url: str, limit: int) -> tuple[bytes, str | None]:
    async with client.stream("GET", url) as response:
        response.raise_for_status()
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > limit:
                raise ValueError("відповідь завелика")
        return bytes(body), response.charset_encoding


async def fetch_page(client: httpx.AsyncClient, url: str) -> str:
    body, charset = await fetch_limited(client, url, MAX_PAGE_BYTES)
    try:
        return body.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


async def find_image(client: httpx.AsyncClient, url: str) -> str | None:
    """Адреса головної картинки статті; None — сторінку прочитано, картинки немає."""
    return main_image(await fetch_page(client, url), url)


async def load_image(client: httpx.AsyncClient, url: str) -> bytes:
    async with asyncio.timeout(IMAGE_TIMEOUT):
        body, _ = await fetch_limited(client, url, MAX_IMAGE_BYTES)
    return body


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
                    page = await fetch_page(self._client, url)
                    image = main_image(page, url)
                    text = await asyncio.to_thread(extract_text, page)
            except Exception as e:  # будь-яка вада сторінки — привід перевірити вручну
                log.warning("Статтю не прочитано: %s (%s)", url, type(e).__name__)
                return UNAVAILABLE
        terms = self._filter.black_terms(text)
        if terms:
            return ArticleCheck("warning", terms, image)
        return replace(ArticleCheck("clean") if len(text) >= MIN_TEXT else UNAVAILABLE, image=image)
