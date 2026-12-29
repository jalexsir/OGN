"""Вихід новин із черги в канал (research.md R7)."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from enum import Enum

import httpx
from telegram import Bot, LinkPreviewOptions, Message
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, InvalidToken, RetryAfter, TelegramError

from ogn.config import KYIV, Config
from ogn.planner import GRACE, DayPlanner
from ogn.post import NoDescription, PostTooLong, post_image, render_post
from ogn.store import News, Store

log = logging.getLogger(__name__)


class Outcome(Enum):
    PUBLISHED = "published"
    RETRY = "retry"
    REFUSED = "refused"
    BAD_CONTENT = "bad_content"
    UNCERTAIN = "uncertain"
    MISSED = "missed"


Notify = Callable[[News, Outcome, str], Awaitable[None]]
_CONTENT_ERRORS = ("can't parse", "message is too long", "message text is empty", "message_too_long", "text must be")
# З'єднання не встановлено, отже запит до Telegram точно не дійшов.
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


class Publisher:
    def __init__(
        self,
        bot: Bot,
        channel_id: str | int,
        store: Store,
        planner: DayPlanner,
        cfg: Config,
        clock: Callable[[], datetime],
        notify: Notify,
    ) -> None:
        self._bot = bot
        self._channel = channel_id
        self._store = store
        self._planner = planner
        self._cfg = cfg
        self._clock = clock
        self._notify = notify
        self._lock = asyncio.Lock()

    async def tick(self) -> None:
        """Щохвилинна перевірка: чи настав час наступної новини."""
        if self._lock.locked():
            return
        async with self._lock:
            now = self._clock()
            late = self._store.clear_overdue(now - GRACE)
            # У тестовому режимі час отримують і новини, що чекали кінця паузи чи зміни режиму.
            if late or self._planner.test_mode:
                self._planner.fill()
            for news in late:
                await self._tell(news, Outcome.MISSED, "")
            due = self._store.due(self._clock())
            if due:
                await self._publish(due[0])

    async def _publish(self, news: News) -> None:
        # Стан дня перевіряється в тому самому запиті, що займає новину:
        # пауза, надіслана мить тому, уже діє.
        test = self._planner.test_mode
        day = self._planner.today() if test else news.planned_at.astimezone(KYIV).date()
        if not self._store.begin_publishing(news.id, day, need_plan=not test):
            return
        news = self._store.get(news.id)
        outcome, detail, message_id = await self._send(news)
        if outcome is Outcome.PUBLISHED:
            self._store.mark_published(news.id, message_id, self._clock())
        elif outcome is Outcome.RETRY:
            self._store.requeue(news.id, keep_time=True)
            return
        elif outcome is Outcome.REFUSED:
            self._store.requeue(news.id, keep_time=False)
            self._planner.fill()
        elif outcome is Outcome.BAD_CONTENT:
            self._store.refuse_content(news.id)
            self._planner.fill()
        else:
            self._store.mark_uncertain(news.id)
        await self._tell(self._store.get(news.id), outcome, detail)

    async def _send(self, news: News) -> tuple[Outcome, str, int | None]:
        try:
            text = render_post(news, self._cfg.rubric(news.rubric))
        except (NoDescription, PostTooLong, StopIteration) as e:
            return Outcome.BAD_CONTENT, str(e) or "рубрики більше немає в налаштуваннях", None
        try:
            message, detail = await self._deliver(news, text)
        except RetryAfter:
            return Outcome.RETRY, "", None
        except BadRequest as e:
            content = any(mark in e.message.lower() for mark in _CONTENT_ERRORS)
            return (Outcome.BAD_CONTENT if content else Outcome.REFUSED), e.message, None
        except (Forbidden, InvalidToken) as e:
            return Outcome.REFUSED, e.message, None
        except TelegramError as e:
            if isinstance(e.__cause__, _NOT_SENT):
                return Outcome.RETRY, "", None
            log.warning("Невідомо, чи вийшов пост %s: %s", news.id, type(e).__name__)
            return Outcome.UNCERTAIN, "", None
        return Outcome.PUBLISHED, detail, message.message_id

    async def _deliver(self, news: News, text: str) -> tuple[Message, str]:
        detail = ""
        if image := post_image(news, self._cfg, text):
            try:
                message = await self._bot.send_photo(
                    chat_id=self._channel, photo=image, caption=text, parse_mode=ParseMode.HTML
                )
                return message, ""
            except BadRequest as e:
                # Явна відмова: нічого не вийшло, тож текстовий пост не буде дублем.
                log.warning("Telegram відхилив картинку новини %s: %s", news.id, e.message)
                detail = f"без картинки, Telegram її відхилив: {e.message}"
        message = await self._bot.send_message(
            chat_id=self._channel,
            text=text,
            parse_mode=ParseMode.HTML,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        return message, detail

    async def _tell(self, news: News, outcome: Outcome, detail: str) -> None:
        try:
            await self._notify(news, outcome, detail)
        except TelegramError as e:
            log.warning("Сповіщення не надіслано: %s", type(e).__name__)
