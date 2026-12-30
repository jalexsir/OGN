from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from ogn.article import ArticleChecker
from ogn.collector import Collector, clean, parse_feed
from ogn.config import Source
from ogn.content_filter import ContentFilter
from ogn.sources import Sources

FEEDS = Path(__file__).parent.parent / "data/feeds"
A = Source("a", "Перше", "https://a.example/feed", True, 3, "people")
B = Source("b", "Друге", "https://b.example/feed", True, 3, "people")


class Site:
    def __init__(self):
        self.feeds = {"a.example": (FEEDS / "rfc822.xml").read_bytes(), "b.example": (FEEDS / "iso8601.xml").read_bytes()}
        self.asked = []

    def __call__(self, request):
        self.asked.append(request.url.host)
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
        return Collector(client, store, c, Sources(c, store), flt, ArticleChecker(client, flt), clock)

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


IMAGE_FEED = """<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel>
<item><title>Перша добра новина міста</title><link>https://a.example/1</link><description>Приємний опис новини.</description>
  <enclosure url="https://a.example/1.jpg" type="image/jpeg" length="1"/><media:content url="https://a.example/other.jpg"/></item>
<item><title>Друга добра новина міста</title><link>https://a.example/2</link><description>Приємний опис новини.</description>
  <enclosure url="https://a.example/2.mp3" type="audio/mpeg" length="1"/><media:content url="/2.jpg" medium="image"/></item>
<item><title>Третя добра новина міста</title><link>https://a.example/3</link>
  <description>Приємний опис новини. &lt;img src="https://a.example/inline.jpg"&gt;</description>
  <media:content url="https://a.example/3.mp4" medium="video"/></item>
</channel></rss>""".encode()


def test_images_in_feed(clock):
    assert [e.image for e in parse_feed(IMAGE_FEED, clock())] == ["https://a.example/1.jpg", "https://a.example/2.jpg", None]


@pytest.mark.parametrize("allowed", [True, False])
async def test_image_from_feed_or_page(make, store, site, allowed):
    article = "Це докладна та приємна розповідь про місто, людей і їхні добрі справи. " * 4

    def pages(request):
        if request.url.path == "/feed":
            return httpx.Response(200, content=IMAGE_FEED)
        head = '<meta property="og:image" content="/page.jpg">'
        return httpx.Response(200, html=f"<html><head>{head}</head><body><article><p>{article}</p></article></body></html>")

    collector = make(replace(A, images=allowed))
    collector._client = collector._checker._client = httpx.AsyncClient(transport=httpx.MockTransport(pages))
    store.source_succeeded("a", collector._clock())
    await collector.collect()
    found = [n.image_url for n in store.with_status("pending")]
    names = ["1.jpg", "2.jpg", "page.jpg"]
    assert found == ([f"https://a.example/{n}" for n in names] if allowed else [None] * 3)


@pytest.mark.parametrize(
    ("link", "own"),
    [
        ("https://itc.ua/ua/1", True),
        ("https://WWW.itc.ua/1", True),
        ("https://games.itc.ua/1", True),
        ("https://speka.ua/1", False),
        ("https://notitc.ua/1", False),
        ("https://itc.ua.example/1", False),
        ("https://[bad", False),
    ],
)
def test_own_links(link, own):
    assert replace(A, link_host="itc.ua").owns(link) is own
    assert A.owns(link)


async def test_foreign_links_are_not_stored(make, store, site):
    site.feeds["a.example"] = site.feeds["a.example"].replace(b"a.example/1<", b"other.example/1<")
    await make(replace(A, link_host="a.example")).collect()
    assert not store.known("https://other.example/1") and store.known("https://a.example/2")
    assert store.source("a").first_run_done


async def test_switched_off_source_is_not_asked(make, store, site):
    c = make()
    store.switch_source("a", False, default=True)
    await c.collect()
    assert "a.example" not in site.asked and "b.example" in site.asked
    assert {n.source_id for n in store.with_status("pending")} <= {"b"}


async def test_news_of_switched_off_source_wait(make, store, add):
    first, second = add("pending", source_id="a"), add("pending", source_id="b")
    removed = add("pending", source_id="вилучене")
    c = make(max_candidates=2)
    store.switch_source("a", False, default=True)
    assert {n.id for n in c.candidates()} == {second, removed} == {n.id for n in c.pending()}
    store.switch_source("a", True, default=True)
    assert first in {n.id for n in c.pending()}


DATED = """<rss version="2.0"><channel>{}</channel></rss>"""


def dated(clock, *hours):
    """Стрічка: новини такого віку в годинах; None — без дати."""
    items = ""
    for h in hours:
        date = f"<pubDate>{clock() - timedelta(hours=h):%a, %d %b %Y %H:%M:%S} +0000</pubDate>" if h is not None else ""
        items += (
            f"<item><title>Добра новина міста</title><link>https://a.example/n{h}</link>"
            f"<description>Приємний опис новини.</description>{date}</item>"
        )
    return DATED.format(items).encode()


async def test_return_takes_only_two_days(make, store, site, clock):
    c = make(A)
    site.feeds["a.example"] = dated(clock, 1)
    await c.collect()
    assert store.count("pending") == 1
    store.switch_source("a", False, default=True)
    clock.now += timedelta(days=30)
    store.switch_source("a", True, default=True)

    feed = dated(clock, 47, 49, None)
    site.feeds["a.example"] = None
    await c.collect()  # невдалий перший збір не скасовує правила
    site.feeds["a.example"] = feed
    for _ in range(2):
        await c.collect()
        assert [n.link for n in store.with_status("pending")] == ["https://a.example/n1", "https://a.example/n47"]
    assert store.count("skipped") == 2
