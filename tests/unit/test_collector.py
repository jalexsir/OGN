from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from ogn.article import ArticleChecker
from ogn.collector import Collector, clean, parse_feed
from ogn.config import Source
from ogn.content_filter import ContentFilter

FEEDS = Path(__file__).parent.parent / "data/feeds"
A = Source("a", "Перше", "https://a.example/feed", True, 3, "people")
B = Source("b", "Друге", "https://b.example/feed", True, 3, "people")


class Site:
    def __init__(self):
        self.feeds = {"a.example": (FEEDS / "rfc822.xml").read_bytes(), "b.example": (FEEDS / "iso8601.xml").read_bytes()}

    def __call__(self, request):
        if request.url.path == "/feed":
            body = self.feeds[request.url.host]
            return httpx.Response(200, content=body) if body else httpx.Response(503)
        text = "Це докладна та приємна розповідь про місто, людей і їхні добрі справи. " * 4
        return httpx.Response(200, html=f"<html><body><article><p>{text}</p></article></body></html>")


@pytest.fixture
def site():
    return Site()


@pytest.fixture
def make(store, cfg, clock, site):
    def _make(*sources, **changes):
        c = replace(cfg, sources=sources or (A, B), **changes)
        client = httpx.AsyncClient(transport=httpx.MockTransport(site))
        flt = ContentFilter(c.rules)
        return Collector(client, store, c, flt, ArticleChecker(client, flt), clock)

    return _make


def test_wordpress_line_and_entities():
    assert clean("The post Назва appeared first on #ШОТАМ . Справжній опис.") == "Справжній опис."
    assert clean("<p>Справжній опис.</p> The post Назва! Ще appeared first on Сайт.") == "Справжній опис."
    assert clean("з&#8217;їзд &amp;laquo;Їжак&amp;raquo;") == "з’їзд «Їжак»"


def test_wordpress_line_in_russian_and_ukrainian():
    assert clean("Опис […] Сообщение Як Кюрі відкрили радій появились сначала на Universe Space Tech .") == "Опис […]"
    assert clean("<p>Опис […]</p>\n<p>Повідомлення <a>Багато ще зим?</a> з&#039;явилось спочатку на <a>Ukraїner</a>.</p>") == "Опис […]"
    assert clean("Повідомлення вчених вразило всіх. Повідомлення Назва з'явилось спочатку на Сайт.") == "Повідомлення вчених вразило всіх."
    untouched = "Повідомлення про рекорд з'явилось спочатку на сайті міста, а потім його підхопили видання з усієї країни й світу."
    assert clean(untouched) == untouched


def test_parsing(site, clock):
    entries = parse_feed(site.feeds["a.example"], clock())
    assert [e.link for e in entries] == [f"https://a.example/{i}" for i in (1, 2, 3, 4)]
    assert entries[0].title == "Учні з’ясували, як рости «соняхам»"
    assert entries[0].summary == "Школярі виростили найвищий сонях в області."
    assert entries[3].published_at is None
    iso = parse_feed(site.feeds["b.example"], clock())
    assert iso[0].published_at.isoformat() == "2027-01-11T04:30:00+00:00"
    assert iso[1].published_at is None


@pytest.mark.parametrize("body", [b"", b"<html>not a feed</html>", b"<rss><channel></channel></rss>"])
def test_broken_feed(body, clock):
    with pytest.raises(ValueError):
        parse_feed(body, clock())


async def test_first_run_skips_archive(make, store, clock):
    summary = await make(A).collect()
    assert (summary.new, summary.filtered, summary.passed) == (2, 1, 1)
    assert store.count("skipped") == 2
    news = store.with_status("pending")[0]
    assert (news.rubric, news.article_check) == ("science", "clean")
    assert store.with_status("filtered")[0].filter_reason.startswith("Війна")


async def test_nothing_repeats_and_later_news_have_no_age_limit(make, store, site):
    c = make(A)
    await c.collect()
    assert (await c.collect()).new == 0
    site.feeds["a.example"] = site.feeds["a.example"].replace(b"a.example/3<", b"a.example/33<").replace(b"a.example/4<", b"a.example/44<")
    summary = await c.collect()
    assert summary.passed == 2


async def test_one_broken_source_does_not_stop_others(make, store, site):
    site.feeds["a.example"] = None
    summary = await make().collect()
    assert summary.failed == ["Перше"] and summary.passed == 1
    assert store.source("a").failing_since and not store.source("a").first_run_done


async def test_news_without_description_is_filtered(make, store, site):
    site.feeds["b.example"] = site.feeds["b.example"].replace("<description>Спортсменка перемогла у фіналі.</description>".encode(), b"<description/>")
    summary = await make(B).collect()
    assert (summary.filtered, summary.passed) == (1, 0)
    assert store.with_status("filtered")[0].filter_reason == "Немає опису"


async def test_round_robin(make, add, clock):
    for i in range(9):
        add("pending", source_id="a", published_at=clock() - timedelta(hours=i))
    add("pending", source_id="b", published_at=clock() - timedelta(days=5))
    c = make()
    assert [n.source_id for n in c.candidates()] == ["a", "b", "a", "a"]
    c = make(replace(A, max_per_run=10), B)
    assert len(c.candidates()) == 10
    c = make(max_candidates=2)
    assert [n.source_id for n in c.candidates()] == ["a", "b"]
