"""Збір новин зі стрічок і відбір кандидатів для редактора."""

import asyncio
import calendar
import html
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import feedparser
import httpx

from ogn.article import ArticleChecker, fetch_limited, web_address
from ogn.config import Config, Source
from ogn.content_filter import ContentFilter
from ogn.post import excerpt
from ogn.sources import Sources
from ogn.store import NewItem, News, Store
from ogn.text import normalize

log = logging.getLogger(__name__)

MAX_FEED_BYTES = 10_000_000
FEED_TIMEOUT = 40
ALERT_AFTER = timedelta(hours=24)
NO_DESCRIPTION = "Немає опису"
_WORDPRESS = re.compile(r"\s*The post .*? appeared first on .*?\.(?=\s|$)", re.S)
# Те саме російською й українською, лише в кінці опису. Початок шукаємо від найближчого
# до кінця слова «Повідомлення», щоб не зачепити його в самому описі.
_WORDPRESS_LOCAL = re.compile(
    r"\s*\b(?:Сообщение|Повідомлення)\s(?:(?!\b(?:Сообщение|Повідомлення)\s).)*?"
    r"\s(?:появил(?:ся|ась|ось|ись) сначала|з['’ʼ]явил(?:ась|ось|ись|ися|ася|ося) спочатку) на .{1,60}$",
    re.S,
)


@dataclass(frozen=True)
class Entry:
    link: str
    title: str
    summary: str
    categories: tuple[str, ...]
    published_at: datetime | None
    image: str | None = None


@dataclass
class Summary:
    new: int = 0
    filtered: int = 0
    passed: int = 0
    failed: list[str] = field(default_factory=list)


def clean(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"<[^>]+>", " ", html.unescape(html.unescape(value)))
    value = re.sub(r"\s+", " ", _WORDPRESS.sub(" ", value)).strip()
    return _WORDPRESS_LOCAL.sub("", value)


def feed_image(entry: feedparser.FeedParserDict, base: str) -> str | None:
    """Головна картинка запису: enclosure, інакше media:content."""
    media = [(m.get("url"), m.get("type") or m.get("medium") or "image") for m in entry.get("media_content", [])]
    files = [(f.get("href"), f.get("type") or "") for f in entry.get("enclosures", [])]
    for address, kind in files + media:
        if kind.lower().startswith("image") and (url := web_address(address, base)):
            return url
    return None


def parse_feed(body: bytes, now: datetime) -> list[Entry]:
    feed = feedparser.parse(body)
    if not feed.entries:
        raise ValueError("у стрічці немає записів")
    entries = []
    for e in feed.entries:
        link, title = e.get("link", "").strip(), clean(e.get("title", ""))
        if not title or not link.lower().startswith(("http://", "https://")):
            continue
        parsed = e.get("published_parsed") or e.get("updated_parsed")
        when = datetime.fromtimestamp(calendar.timegm(parsed), UTC) if parsed else None
        if when and when > now + timedelta(minutes=10):
            when = None
        categories = tuple(clean(t.term) for t in e.get("tags", []) if t.get("term"))
        entries.append(Entry(link, title, clean(e.get("summary", "")), categories, when, feed_image(e, link)))
    return entries


class Collector:
    def __init__(
        self,
        client: httpx.AsyncClient,
        store: Store,
        cfg: Config,
        sources: Sources,
        content_filter: ContentFilter,
        checker: ArticleChecker,
        clock: Callable[[], datetime],
    ) -> None:
        self._client = client
        self._store = store
        self._cfg = cfg
        self._sources = sources
        self._filter = content_filter
        self._checker = checker
        self._clock = clock
        self._lock = asyncio.Lock()
        self.last_run: datetime | None = None

    async def collect(self) -> Summary | None:
        """Збирає новини; None, якщо збір уже триває."""
        if self._lock.locked():
            return None
        async with self._lock:
            summary = Summary()
            await asyncio.gather(*(self._collect_source(s, summary) for s in self._sources.active))
            self.last_run = self._clock()
            return summary

    async def _collect_source(self, source: Source, summary: Summary) -> None:
        now = self._clock()
        try:
            async with asyncio.timeout(FEED_TIMEOUT):
                body, _ = await fetch_limited(self._client, source.url, MAX_FEED_BYTES)
                entries = await asyncio.to_thread(parse_feed, body, now)
        except Exception as e:  # збій одного джерела не зупиняє інших (FR-008)
            log.warning("Джерело %s недоступне: %s", source.id, type(e).__name__)
            self._store.source_failed(source.id, now)
            summary.failed.append(source.name)
            return
        first_run = not self._store.source(source.id).first_run_done
        oldest = now - timedelta(hours=self._cfg.first_run_hours)
        own = [e for e in entries if source.owns(e.link)]
        if len(own) < len(entries):
            log.info("Джерело %s: пропущено посилань на інші сайти: %d", source.id, len(entries) - len(own))
        for entry in own:
            if self._store.known(entry.link):
                continue
            skip = first_run and (entry.published_at is None or entry.published_at < oldest)
            item = await self._judge(source, entry, skip)
            if self._store.add(item, self._clock()) is None or skip:
                continue
            summary.new += 1
            if item.status == "filtered":
                summary.filtered += 1
            else:
                summary.passed += 1
        self._store.source_succeeded(source.id, self._clock())

    async def _judge(self, source: Source, entry: Entry, skip: bool) -> NewItem:
        base = dict(
            link=entry.link, source_id=source.id, source_name=source.name, title=entry.title,
            summary=entry.summary, categories=entry.categories, published_at=entry.published_at,
        )
        if skip:
            return NewItem(**base, status="skipped")
        reason = self._filter.reject_reason(entry.title, entry.summary, entry.categories)
        if not reason and not excerpt(entry.summary):
            reason = NO_DESCRIPTION
        if reason:
            return NewItem(**base, status="filtered", filter_reason=reason)
        check = await self._checker.check(entry.link)
        return NewItem(
            **base, article_check=check.status, article_terms=check.terms, rubric=self._rubric(source, entry),
            image_url=(entry.image or check.image) if source.images else None,
        )

    def _rubric(self, source: Source, entry: Entry) -> str:
        names = {normalize(c) for c in entry.categories}
        return next((r.key for r in self._cfg.rubrics if names & set(r.categories)), source.default_rubric)

    def pending(self) -> list[News]:
        """Ще не показані новини; вимкнені джерела чекають увімкнення."""
        muted = {s.id for s in self._sources.all if self._sources.muted(s.id)}
        return [n for n in self._store.with_status("pending") if n.source_id not in muted]

    def candidates(self) -> list[News]:
        """Нові новини по колу між джерелами, найсвіжіші першими (FR-009)."""
        order = {s.id: s.max_per_run for s in self._cfg.sources}
        groups: dict[str, list[News]] = {}
        pending = self.pending()
        pending.sort(key=lambda n: n.published_at or n.collected_at, reverse=True)
        for news in pending:
            group = groups.setdefault(news.source_id, [])
            if len(group) < order.get(news.source_id, 1):
                group.append(news)
        chosen: list[News] = []
        while any(groups.values()) and len(chosen) < self._cfg.max_candidates:
            for group in groups.values():
                if group and len(chosen) < self._cfg.max_candidates:
                    chosen.append(group.pop(0))
        return chosen

    def broken_sources(self) -> list[tuple[Source, datetime]]:
        """Джерела, про тривалий збій яких ще не повідомлено."""
        now = self._clock()
        states = [(s, self._store.source(s.id)) for s in self._sources.active]
        return [
            (s, st.failing_since)
            for s, st in states
            if st.failing_since and not st.alerted and now - st.failing_since > ALERT_AFTER
        ]
