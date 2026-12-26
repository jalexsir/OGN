from pathlib import Path

import httpx
import pytest

from ogn.article import ArticleChecker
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
