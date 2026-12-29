from pathlib import Path

import httpx
import pytest

from ogn.article import MAX_IMAGE_BYTES, ArticleChecker, find_image, load_image, main_image
from ogn.content_filter import ContentFilter

PAGES = Path(__file__).parent.parent / "data/articles"


def checker(cfg, handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)
    return ArticleChecker(client, ContentFilter(cfg.rules), timeout=5)


@pytest.mark.parametrize(
    ("page", "status", "terms"),
    [
        ("hidden_war.html", "warning", ("полеглих",)),
        ("charity.html", "warning", ("воїнів",)),
        ("popup_and_asides.html", "clean", ()),
    ],
)
async def test_pages(cfg, page, status, terms):
    body = (PAGES / page).read_bytes()
    result = await checker(cfg, lambda r: httpx.Response(200, content=body)).check("https://e.com/1")
    assert (result.status, result.terms) == (status, terms)


def broken(_):
    raise httpx.ConnectError("немає мережі")


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(404),
        lambda r: httpx.Response(200, content=b"<html><body></body></html>"),
        lambda r: httpx.Response(200, content=b"x" * 5_000_001),
        broken,
    ],
)
async def test_unreadable_page_is_flagged(cfg, handler):
    assert (await checker(cfg, handler).check("https://e.com/1")).status == "unavailable"


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ('<meta property="og:image" content="https://cdn.e.com/a.jpg?x=1&amp;y=2" />', "https://cdn.e.com/a.jpg?x=1&y=2"),
        ("<META content='/img/a.webp' property='og:image'>", "https://e.com/img/a.webp"),
        ('<meta property="og:image:width" content="100"><meta name="og:image" content="//c.e.com/b.png">', "https://c.e.com/b.png"),
        ('<meta property="og:image" content=""><img src="https://e.com/inline.jpg">', None),
        ('<meta property="og:image" content="data:image/png;base64,AAAA">', None),
        ('<meta property="og:image" content="http://[bad">', None),
    ],
)
def test_main_image(tag, expected):
    assert main_image(f"<html><head>{tag}</head></html>", "https://e.com/news/1") == expected


async def test_image_is_found_even_without_text(cfg):
    page = b'<html><head><meta property="og:image" content="/a.jpg"></head><body></body></html>'
    result = await checker(cfg, lambda r: httpx.Response(200, content=page)).check("https://e.com/1")
    assert (result.status, result.image) == ("unavailable", "https://e.com/a.jpg")


async def test_load_image():
    def site(request):
        return httpx.Response(200, content=b"x" * (MAX_IMAGE_BYTES + (request.url.path == "/big")))

    async with httpx.AsyncClient(transport=httpx.MockTransport(site)) as client:
        assert len(await load_image(client, "https://e.com/ok")) == MAX_IMAGE_BYTES
        with pytest.raises(ValueError):
            await load_image(client, "https://e.com/big")


async def test_find_image():
    pages = {
        "/with": httpx.Response(200, html='<meta property="og:image" content="/a.jpg">'),
        "/without": httpx.Response(200, html="<html></html>"),
        "/gone": httpx.Response(404),
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: pages[r.url.path])) as client:
        assert await find_image(client, "https://e.com/with") == "https://e.com/a.jpg"
        assert await find_image(client, "https://e.com/without") is None
        with pytest.raises(httpx.HTTPStatusError):
            await find_image(client, "https://e.com/gone")
