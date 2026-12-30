"""Стрічка → фільтр → картка → рішення → черга, з перезапуском посередині."""

from functools import partial

import httpx

from chat import Chat, buttons
from conftest import CHANNEL, EDITOR_ID
from ogn.article import ArticleChecker, find_image, load_image
from ogn.collector import Collector
from ogn.content_filter import ContentFilter
from ogn.editor import Editor
from ogn.planner import DayPlanner
from ogn.sources import Sources
from ogn.store import Store

ITEM = "<item><title>{}</title><link>https://shotam.info/{}</link><description>Приємна новина.</description><pubDate>Mon, 11 Jan 2027 06:00:00 +0200</pubDate></item>"
FEED = "<rss version='2.0'><channel><title>x</title>{}</channel></rss>".format(
    ITEM.format("Школярка виростила рідкісну орхідею", 1)
    + ITEM.format("Містяни відкрили бібліотеку під липами", 2)
    + ITEM.format("Військові відбили штурм", 3)
)


def site(request):
    if request.url.host != "shotam.info":
        return httpx.Response(503)
    if "feed" in request.url.path:
        return httpx.Response(200, content=FEED.encode())
    return httpx.Response(200, html="<article><p>" + "Приємна історія про людей і їхнє місто. " * 9 + "</p></article>")


async def test_selection(tmp_path, bot, cfg, clock):
    path = tmp_path / "ogn.db"

    def start():
        store = Store(path)
        client = httpx.AsyncClient(transport=httpx.MockTransport(site))
        flt = ContentFilter(cfg.rules)
        planner = DayPlanner(store, cfg, clock)
        sources = Sources(cfg, store)
        collector = Collector(client, store, cfg, sources, flt, ArticleChecker(client, flt), clock)
        editor = Editor(
            bot, EDITOR_ID, CHANNEL, store, cfg, sources, planner, collector, clock,
            partial(load_image, client), partial(find_image, client),
        )
        return store, Chat(editor, clock)

    store, chat = start()
    await chat.write("/collect")
    cards = [m for m in bot.chat if m.reply_markup]
    assert len(cards) == 2 and store.count("filtered") == 1
    await chat.press(buttons(cards[0])["✅ Публікувати"])
    store.close()

    store, chat = start()
    await chat.press(buttons(cards[1])["❌ Відхилити"])
    before = len([m for m in bot.chat if m.reply_markup])
    await chat.write("/collect")
    assert len([m for m in bot.chat if m.reply_markup]) == before
    assert len(store.queue()) == 1 and bot.posts == []
    store.close()
