import tomllib
from dataclasses import replace
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest
from telegram.error import BadRequest

from ogn.config import KYIV, parse_config
from ogn.planner import DayPlanner
from ogn.sources import Sources
from ogn.store import NewItem, Store

ROOT = Path(__file__).parent.parent
EDITOR_ID = 111
CHANNEL = "@test_channel"


class Clock:
    """Керований годинник; час задається за Києвом."""

    def __init__(self) -> None:
        self.at("2027-01-11 07:00")

    def at(self, value: str) -> None:
        self.now = datetime.fromisoformat(value).replace(tzinfo=KYIV).astimezone(UTC)

    def __call__(self) -> datetime:
        return self.now


class FakeBot:
    """Записує виклики; помилки для каналу задаються чергою `fail`."""

    def __init__(self) -> None:
        self.sent: list[SimpleNamespace] = []
        self.edits: list[SimpleNamespace] = []
        self.documents: list[SimpleNamespace] = []
        self.fail: list[Exception] = []
        self.fail_photo: list[Exception] = []
        self.refuse_images = False
        self.refused_photos: list = []  # файли або file_id, яких Telegram не приймає
        self.not_photos: list = []  # файли, які Telegram приймає не як фото
        self.deleted: list[int] = []
        self.on_channel_send = None
        self._ids = count(1)

    async def send_message(self, chat_id, text, **kwargs):
        if chat_id == CHANNEL:
            if self.on_channel_send:
                await self.on_channel_send()
            if self.fail:
                raise self.fail.pop(0)
        message = SimpleNamespace(message_id=next(self._ids), chat_id=chat_id, text=text, **kwargs)
        self.sent.append(message)
        return message

    async def send_photo(self, chat_id, photo, caption=None, **kwargs):
        if chat_id == CHANNEL:
            if self.on_channel_send:
                await self.on_channel_send()
            if self.fail_photo:
                raise self.fail_photo.pop(0)
        elif self.refuse_images or photo in self.refused_photos:
            raise BadRequest("IMAGE_PROCESS_FAILED")
        number = next(self._ids)
        file_id = photo if isinstance(photo, str) else f"file-{number}"
        sizes = [] if photo in self.not_photos else [SimpleNamespace(file_id="small"), SimpleNamespace(file_id=file_id)]
        message = SimpleNamespace(
            message_id=number, chat_id=chat_id, text=caption, photo=sizes, sent_photo=photo, reply_markup=None, **kwargs
        )
        self.sent.append(message)
        return message

    async def delete_message(self, chat_id, message_id):
        self.deleted.append(message_id)

    async def edit_message_text(self, **kwargs):
        self.edits.append(SimpleNamespace(**kwargs))

    async def send_document(self, **kwargs):
        self.documents.append(SimpleNamespace(**kwargs))

    @property
    def posts(self):
        return [m for m in self.sent if m.chat_id == CHANNEL]

    @property
    def chat(self):
        return [m for m in self.sent if m.chat_id == EDITOR_ID]


@pytest.fixture
def raw_config() -> dict:
    return tomllib.loads((ROOT / "config/channel.toml").read_text(encoding="utf-8"))


@pytest.fixture
def cfg(raw_config, request):
    """Розклад, хоч би який режим увімкнено у файлі; позначка `delayed` вмикає тестовий режим."""
    raw_config["schedule"]["slots"] = ["09:00", "13:00", "17:00", "21:00"]
    raw_config.pop("test_mode", None)
    cfg = parse_config(raw_config)
    return replace(cfg, test_delay_minutes=15) if request.node.get_closest_marker("delayed") else cfg


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def bot():
    return FakeBot()


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "ogn.db")
    yield s
    s.close()


@pytest.fixture
def planner(store, cfg, clock):
    return DayPlanner(store, cfg, clock)


@pytest.fixture
def add(store, clock):
    """Додає новину й доводить її до потрібного стану."""
    numbers = count(1)

    def _add(status="queued", **fields):
        n = next(numbers)
        values = dict(
            link=f"https://example.com/{n}", source_id="shotam", source_name="ШоТам", title=f"Добра новина {n}",
            summary="Короткий опис.", article_check="clean", rubric="people", status="filtered" if status == "filtered" else "pending",
        ) | fields
        news_id = store.add(NewItem(**values), clock())
        if status in ("sent", "queued"):
            assert store.mark_sent(news_id, 1000 + n)
        if status == "queued":
            assert store.approve(news_id, clock())
        return news_id

    return _add


class FakeCollector:
    """Збір без мережі: показує все, що чекає."""

    def __init__(self, store, sources):
        self._store = store
        self._sources = sources
        self.last_run = None
        self.busy = False

    async def collect(self):
        from ogn.collector import Summary

        return None if self.busy else Summary(new=3, filtered=2, passed=1, failed=["Куншт"])

    def pending(self):
        return [n for n in self._store.with_status("pending") if not self._sources.muted(n.source_id)]

    candidates = pending

    def broken_sources(self):
        return []


@pytest.fixture
def sources(cfg, store):
    return Sources(cfg, store)


@pytest.fixture
def collector(store, sources):
    return FakeCollector(store, sources)


@pytest.fixture
def images():
    """Файли на сайтах: адреса → вміст; решта адрес недоступна."""
    return {"https://e.com/1.jpg": b"jpeg"}


@pytest.fixture
def pages():
    """Головні картинки сторінок: посилання → адреса; None — картинки немає, решта сторінок недоступна."""
    return {}


@pytest.fixture
def editor(bot, store, cfg, sources, planner, collector, clock, images, pages):
    from ogn.editor import Editor

    async def load(url):
        return images[url]

    async def find(link):
        return pages[link]

    return Editor(bot, EDITOR_ID, CHANNEL, store, cfg, sources, planner, collector, clock, load, find)


@pytest.fixture
def chat(editor, clock):
    from chat import Chat

    return Chat(editor, clock)
