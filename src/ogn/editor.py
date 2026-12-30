"""Приватний чат редактора (contracts/editor-chat.md)."""

import asyncio
import html
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time

from telegram import (
    Bot,
    ForceReply,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    ReplyParameters,
    Update,
)
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError

from ogn.collector import Collector
from ogn.config import KYIV, Config
from ogn.images import BadImage, to_jpeg
from ogn.planner import DayPlanner
from ogn.post import NoDescription, PostTooLong, description, excerpt, fits_caption, render_post
from ogn.publisher import Outcome
from ogn.sources import Sources
from ogn.store import News, Store
from ogn.text import normalize

log = logging.getLogger(__name__)

NOTE_LIMIT = 500
CARD_IMAGE_TIMEOUT = 60
RETRY_TIMEOUT = 20  # редактор чекає відповіді, а решта його повідомлень стоїть у черзі
PROMPT = "Текст для новини №{}"
_PROMPT_RE = re.compile(r"Текст для новини №(\d+)")
_CALLBACK = re.compile(
    r"(?P<act>[axmtdpnf]):(?P<id>\d{1,12})"
    r"|(?P<rub>r):(?P<rid>\d{1,12}):(?P<key>[a-z0-9_]{1,20})"
    r"|(?P<img>i):(?P<iid>\d{1,12}):(?P<on>[01])"
    r"|(?P<src>s):(?P<sid>[a-z0-9_]{1,40}):(?P<want>[01])"
    r"|(?P<ok>ok):(?P<okday>\d{4}-\d\d-\d\d):(?P<n>\d)"
    r"|(?P<day_act>ps|go):(?P<day>\d{4}-\d\d-\d\d)"
)
_STATUS = {
    "pending": "ще не показана",
    "sent": "чекає рішення",
    "rejected": "❌ Відхилено",
    "publishing": "надсилається в канал",
    "uncertain": "невідомо, чи вийшла: перевірте канал",
    "published": "✅ Вийшла в каналі",
}
_IMAGE_ISSUES = {
    None: "ще не шукали",
    "missing": "у статті її немає",
    "download": "не вдалося завантажити",
    "telegram": "Telegram не прийняв",
}
HELP = """Тут ви відбираєте новини для каналу «Тільки хороші новини».

{mode} Напишіть «Сьогодні пауза», і канал мовчатиме до завтра.

/plan — план на сьогодні
/pause, /resume — пауза і продовження
/collect — зібрати новини зараз
/pending — новини без рішення
/queue — черга
/filtered — що відсіяно й чому
/sources — джерела: увімкнути чи вимкнути
/status — стан"""


HELP_SCHEDULE = "Щоранку приходить план дня: без вашого «Публікуємо» новини з черги не виходять."
HELP_TEST = "🧪 Тестовий режим: схвалена новина виходить через {} хв, без плану дня."


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def esc(text: str, limit: int = 300) -> str:
    return html.escape(cut(text, limit))


def local(when: datetime, fmt: str = "%H:%M") -> str:
    return when.astimezone(KYIV).strftime(fmt)


def button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


class Editor:
    def __init__(
        self,
        bot: Bot,
        editor_id: int,
        channel_id: str | int,
        store: Store,
        cfg: Config,
        sources: Sources,
        planner: DayPlanner,
        collector: Collector,
        clock: Callable[[], datetime],
        load_image: Callable[[str], Awaitable[bytes]],
        find_image: Callable[[str], Awaitable[str | None]],
    ) -> None:
        self._bot = bot
        self._id = editor_id
        self._channel = channel_id
        self._store = store
        self._cfg = cfg
        self._sources = sources
        self._planner = planner
        self._collector = collector
        self._clock = clock
        self._load_image = load_image
        self._find_image = find_image
        self._cards = asyncio.Lock()
        self._test_plan_id: int | None = None  # останнє повідомлення /plan у тестовому режимі
        self._commands = {
            "start": self._help,
            "help": self._help,
            "plan": self.show_plan,
            "pause": self._pause_today,
            "resume": self._resume_today,
            "collect": self._collect,
            "pending": self._pending,
            "queue": self._queue,
            "filtered": self._filtered,
            "status": self._status,
            "sources": self._sources_command,
        }

    # --- вхідні події ---

    def _allowed(self, update: Update) -> bool:
        user, chat = update.effective_user, update.effective_chat
        return bool(user and chat and user.id == self._id and chat.id == self._id)

    async def on_message(self, update: Update, _context=None) -> None:
        message = update.message
        if not self._allowed(update) or message is None or not message.text:
            return
        text = message.text.strip()
        if m := re.match(r"/(\w+)(?:@\w+)?(?:\s|$)", text):
            name = m.group(1).lower()
            if name == "pause":
                await self._pause(message.date.astimezone(KYIV).date())
            elif name in self._commands:
                await self._commands[name]()
            else:
                await self._say("Такої команди немає. Перелік: /start")
            return
        phrase = normalize(text).rstrip(" .!…")
        # Дата самого повідомлення: учорашня пауза, отримана після простою, не зупиняє сьогодні.
        if phrase == "сьогодні пауза":
            await self._pause(message.date.astimezone(KYIV).date())
        elif phrase == "продовжити":
            await self._resume_today()
        elif news_id := self._prompted(message):
            await self._save_note(news_id, text)
        else:
            await self._say("Не зрозумів. Щоб зупинити канал, напишіть «Сьогодні пауза». Довідка: /start")

    @staticmethod
    def _prompted(message: Message) -> int | None:
        reply = message.reply_to_message
        if not reply or not reply.from_user or not reply.from_user.is_bot:
            return None
        m = _PROMPT_RE.match(reply.text or "")
        return int(m.group(1)) if m else None

    async def on_callback(self, update: Update, _context=None) -> None:
        query = update.callback_query
        if not self._allowed(update) or query is None:
            return
        m = _CALLBACK.fullmatch(query.data or "")
        answer = "Ця кнопка вже не діє"
        if m:
            message_id = query.message.message_id if query.message else None
            if m["ok"]:
                answer = await self._confirm(m["okday"], int(m["n"]))
            elif m["day_act"]:
                answer = await self._day_action(m["day_act"], m["day"])
            elif m["src"]:
                answer = await self._switch_source(m["sid"], m["want"] == "1", message_id)
            else:
                news = self._store.get(int(m["id"] or m["rid"] or m["iid"]))
                if news:
                    answer = await self._news_action(
                        m["act"] or m["rub"] or m["img"], news, m["key"] or m["on"], message_id
                    )
        try:
            await query.answer(answer)
        except BadRequest:
            pass  # відповідь на стару кнопку вже не приймається

    async def _news_action(self, act: str, news: News, key: str | None, message_id: int | None) -> str:
        store = self._store
        if act == "m":
            if news.status not in ("sent", "queued"):
                return self._state(news)
            await self._edit(message_id, self.card_text(news), self._rubric_keyboard(news))
            return "Оберіть рубрику"
        if act == "t":
            if news.status not in ("sent", "queued"):
                return self._state(news)
            await self._say(PROMPT.format(news.id) + f": 1–2 речення, до {NOTE_LIMIT} символів", ForceReply())
            return "Напишіть текст у відповідь"

        if act == "f":
            return await self._retry_image(news, message_id)

        in_plan = False
        if act == "r":
            changed = self._cfg.has_rubric(key) and store.set_rubric(news.id, key)
            answer = "Рубрику змінено"
        elif act == "i":
            changed = self._cfg.images_allowed(news.source_id) and store.set_image_off(news.id, key == "0")
            answer = "Вийде без картинки" if key == "0" else "Картинку повернуто"
        elif act == "a":
            if news.status == "sent" and not description(news):
                return "Немає опису: спершу додайте свій текст"
            changed = store.approve(news.id, self._clock())
            answer = "Додано в чергу"
        elif act == "x":
            changed = store.reject(news.id)
            answer = "Відхилено"
        elif act == "d":
            changed = store.remove_from_queue(news.id)
            answer = "Прибрано з черги"
            in_plan = True
        elif act == "p":
            changed = store.confirm_published(news.id, self._clock())
            answer = "Позначено як опубліковану"
        else:
            changed = store.retry_uncertain(news.id)
            answer = "Повернуто в чергу"
        if not changed:
            return self._state(store.get(news.id))
        if act in "adn":
            self._planner.fill()
            await self._refresh_plan()
        news = store.get(news.id)
        if in_plan or act in "pn":
            message_id = news.editor_message_id
        await self._edit(message_id, self.card_text(news), self._card_keyboard(news))
        return answer

    # --- картка новини ---

    def _state(self, news: News) -> str:
        if news.status == "queued":
            f = self._planner.forecast(news.id)
            if self._planner.test_mode:
                return self._test_state(f.when)
            if f.when:
                tail = ", якщо підтвердите план" if f.needs_confirmation else ""
                return f"🕒 У черзі: сьогодні о {local(f.when)}{tail}"
            return "🕒 У черзі: завтра" if f.days == 1 else f"⚠️ У черзі: вийде через {f.days} дн."
        return _STATUS[news.status]

    def _test_state(self, when: datetime | None) -> str:
        if when is None:
            return "⏸ У черзі: вийде після паузи"
        today = when.astimezone(KYIV).date() == self._planner.today()
        return "🕒 У черзі: вийде " + ("" if today else f"{local(when, '%d.%m')} ") + f"о {local(when)}"

    def card_text(self, news: News) -> str:
        lines = [f"<b>{esc(news.title)}</b>"]
        # Редактор бачить той самий опис, який вийде в каналі.
        if not news.editor_note:
            lines.append(html.escape(excerpt(news.summary)) or "⚠️ немає опису: без вашого тексту новина не вийде")
        when = local(news.published_at, "%d.%m %H:%M") if news.published_at else "дата невідома"
        lines.append(f'<a href="{html.escape(news.link)}">{esc(news.source_name)}</a> · {when}')
        if news.article_check == "warning":
            lines.append("⚠️ у статті згадано: " + esc(", ".join(news.article_terms)))
        elif news.article_check == "unavailable":
            lines.append("⚠️ статтю не вдалося прочитати: перевірте самі")
        if self._cfg.has_rubric(news.rubric or ""):
            rubric = self._cfg.rubric(news.rubric)
            lines.append(f"Рубрика: {rubric.emoji} {esc(rubric.name)}")
        if mark := self._image_mark(news):
            lines.append(mark)
        if news.editor_note:
            lines.append("Ваш текст замість опису: " + esc(news.editor_note, NOTE_LIMIT))
        if news.status != "sent" and news.status != "pending":
            lines.append(f"<b>{self._state(news)}</b>")
        return "\n\n".join(lines)

    def _has_image(self, news: News) -> bool:
        return news.image_file_id is not None and self._cfg.images_allowed(news.source_id)

    def _image_mark(self, news: News) -> str:
        if not self._cfg.images_allowed(news.source_id):
            return "без картинки: вимкнено для джерела"
        if news.image_file_id is None:
            return f"без картинки: {_IMAGE_ISSUES[news.image_issue]}"
        if news.image_off:
            return "без картинки: ви її прибрали"
        try:
            fits = fits_caption(render_post(news, self._cfg.rubric(news.rubric)))
        except (NoDescription, PostTooLong, StopIteration):
            return ""  # про таку ваду попереджають інші позначки або сама публікація
        return "" if fits else "⚠️ текст задовгий для підпису: вийде без картинки"

    def _card_keyboard(self, news: News) -> InlineKeyboardMarkup | None:
        extra = [button("Рубрика", f"m:{news.id}"), button("✍️ Додати текст", f"t:{news.id}")]
        rows = [extra]
        if self._has_image(news):
            title, on = ("🖼 Повернути картинку", 1) if news.image_off else ("🖼 Без картинки", 0)
            rows.append([button(title, f"i:{news.id}:{on}")])
        elif self._cfg.images_allowed(news.source_id):
            rows.append([button("🔄 Знайти картинку", f"f:{news.id}")])
        if news.status in ("pending", "sent"):
            main = [button("✅ Публікувати", f"a:{news.id}"), button("❌ Відхилити", f"x:{news.id}")]
            return InlineKeyboardMarkup([main, *rows])
        if news.status == "queued":
            return InlineKeyboardMarkup([*rows, [button("Прибрати", f"d:{news.id}")]])
        return None

    def _rubric_keyboard(self, news: News) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            [
                [button(f"{'✓ ' if r.key == news.rubric else ''}{r.emoji} {r.name}", f"r:{news.id}:{r.key}")]
                for r in self._cfg.rubrics
            ]
        )

    async def send_cards(self) -> int:
        """Показує редакторові нові новини."""
        sent = 0
        # Картинки завантажуються довго: без блокування /collect показав би ті самі новини вдруге.
        async with self._cards:
            for news in self._collector.candidates():
                # Редактор міг вимкнути джерело, поки надсилалися попередні картки чи завантажувалася картинка.
                if self._sources.muted(news.source_id):
                    continue
                image_id = await self._show_image(news, CARD_IMAGE_TIMEOUT)
                if self._sources.muted(news.source_id):
                    await self._delete(image_id)
                    continue
                try:
                    message = await self._send_card(news, image_id, quiet=self._is_night())
                except TelegramError as e:
                    log.warning("Картку не надіслано: %s", type(e).__name__)
                    break  # новина лишається pending до наступного збору
                self._store.mark_sent(news.id, message.message_id)
                sent += 1
        return sent

    async def _send_card(self, news: News, image_id: int | None, *, quiet: bool = False) -> Message:
        news = self._store.get(news.id)  # показ картинки міг змінити її стан
        return await self._say(self.card_text(news), self._card_keyboard(news), quiet=quiet, reply_to=image_id)

    async def _retry_image(self, news: News, message_id: int | None) -> str:
        """Нова спроба на прохання редактора; час виходу не змінюється."""
        if news.status not in ("sent", "queued"):
            return self._state(news)
        if not self._cfg.images_allowed(news.source_id):
            return "Картинки цього джерела вимкнено"
        if self._has_image(news):
            return "Картинка вже є"
        image_id = await self._show_image(news, RETRY_TIMEOUT)
        news = self._store.get(news.id)
        if image_id is None:
            await self._edit(message_id, self.card_text(news), self._card_keyboard(news))
            return f"Картинки немає: {_IMAGE_ISSUES[news.image_issue]}"
        message = await self._say(self.card_text(news), self._card_keyboard(news), reply_to=image_id)
        self._store.set_message(news.id, message.message_id)
        return "Картинку знайдено"

    async def _show_image(self, news: News, timeout: float) -> int | None:
        """Показує картинку й запам'ятовує файл; будь-яка невдача означає картку без неї, але з причиною."""
        if not self._cfg.images_allowed(news.source_id):
            return None
        try:
            async with asyncio.timeout(timeout):
                if news.image_file_id:
                    try:
                        return (await self._send_photo(news.image_file_id)).message_id
                    except BadRequest as e:  # наприклад, файл належав попередньому боту
                        log.warning("Файл картинки новини %s не діє: %s", news.id, e.message)
                        self._store.forget_image(news.id)
                url = news.image_url or await self._find_image(news.link)
                if url is None:
                    self._store.set_image_issue(news.id, "missing")
                    return None
                self._store.set_image_url(news.id, url)
                message = await self._send_file(news, await self._load_image(url))
        except Exception as e:  # сайт, формат чи Telegram: новина важливіша за картинку
            log.warning("Картинку новини %s не показано: %s: %s", news.id, type(e).__name__, e)
            self._store.set_image_issue(news.id, "telegram" if isinstance(e, (BadRequest, BadImage)) else "download")
            return None
        self._store.set_image(news.id, message.photo[-1].file_id)
        return message.message_id

    async def _send_photo(self, photo: str | bytes) -> Message:
        return await self._bot.send_photo(chat_id=self._id, photo=photo, disable_notification=True, read_timeout=20)

    async def _send_file(self, news: News, data: bytes) -> Message:
        """Надсилає оригінал; якщо Telegram не приймає його як фото — один раз у JPEG."""
        try:
            message = await self._send_photo(data)
            if message.photo:
                return message
            await self._bot.delete_message(self._id, message.message_id)
            reason = "прийнято не як фото"
        except BadRequest as e:
            reason = e.message
        log.info("Картинку новини %s перетворюємо на JPEG: %s", news.id, reason)
        message = await self._send_photo(await to_jpeg(data))
        if not message.photo:
            raise BadImage("JPEG прийнято не як фото")
        return message

    def _is_night(self) -> bool:
        now = self._clock().astimezone(KYIV).time()
        return now >= time(22) or now < self._cfg.plan_at

    async def _save_note(self, news_id: int, text: str) -> None:
        if len(text) > NOTE_LIMIT:
            await self._say(f"Задовго: {len(text)} символів із {NOTE_LIMIT}. Скоротіть і надішліть ще раз відповіддю на запит.")
            return
        if not self._store.set_note(news_id, text):
            await self._say("Цю новину вже не можна змінити.")
            return
        news = self._store.get(news_id)
        await self._edit(news.editor_message_id, self.card_text(news), self._card_keyboard(news))
        await self._say("Текст додано.")

    # --- план дня ---

    def _plan_view(self) -> tuple[str, InlineKeyboardMarkup | None]:
        plan = self._planner.plan()
        day = self._planner.today()
        head = f"📋 <b>План на {day:%d.%m}</b>"
        waiting = len(self._store.queue())
        if self._planner.test_mode and not (plan and plan.status == "paused"):
            return self._test_view()
        if plan is None:
            return f"{head}\n\nПрийде о {self._cfg.plan_at:%H:%M}. У черзі новин: {waiting}.", None
        if plan.status == "paused":
            text = f"⏸ <b>Сьогодні пауза</b>\n\nЗ черги нічого не виходить. Чекають новин: {waiting}."
            return text, InlineKeyboardMarkup([[button("Продовжити", f"go:{day}")]])

        items = self._planner.preview()
        lines = [f"{local(when)} — {esc(n.title, 150)} ({esc(n.source_name, 40)})" for when, n in items]
        body = "\n".join(lines) or "Черга порожня."
        rows = []
        if plan.status == "proposed":
            if waiting > len(items):
                body += f"\n\nУ черзі ще {waiting - len(items)}."
            foot = "Без підтвердження новини з черги не виходять."
            rows.append([button("✅ Публікуємо", f"ok:{day}:{self._planner.base_limit}")])
            more = self._planner.suggested_limit()
            if more > self._planner.base_limit:
                rows.append([button(f"Публікуємо до {more} новин", f"ok:{day}:{more}")])
        else:
            foot = "✅ Підтверджено. Схвалене протягом дня займе вільні години."
        rows += [[button(f"Прибрати {local(when)}", f"d:{n.id}")] for when, n in items]
        rows.append([button("⏸ Сьогодні пауза", f"ps:{day}")])
        return f"{head}\n\n{body}\n\n{foot}", InlineKeyboardMarkup(rows)

    def _test_view(self) -> tuple[str, InlineKeyboardMarkup]:
        queue = [n for n in self._store.queue() if n.planned_at]
        shown = sorted(queue, key=lambda n: n.planned_at)[:20]
        lines = [f"{local(n.planned_at)} — {esc(n.title, 100)} ({esc(n.source_name, 40)})" for n in shown]
        if len(queue) > len(shown):
            lines.append(f"…і ще {len(queue) - len(shown)}")
        head = f"🧪 Тестовий режим: вихід через {self._cfg.test_delay_minutes} хв після схвалення"
        rows = [[button(f"Прибрати {local(n.planned_at)}", f"d:{n.id}")] for n in shown]
        rows.append([button("⏸ Сьогодні пауза", f"ps:{self._planner.today()}")])
        return f"<b>{head}</b>\n\n" + ("\n".join(lines) or "Черга порожня."), InlineKeyboardMarkup(rows)

    async def show_plan(self) -> None:
        text, keyboard = self._plan_view()
        message = await self._say(text, keyboard)
        if self._planner.test_mode:
            self._test_plan_id = message.message_id
        elif self._planner.plan():
            self._store.set_plan_message(self._planner.today(), message.message_id)

    async def _refresh_plan(self) -> None:
        plan = self._planner.plan()
        message_id = self._test_plan_id if self._planner.test_mode else plan and plan.message_id
        if message_id:
            await self._edit(message_id, *self._plan_view())

    async def morning(self) -> None:
        """Надсилає план дня, коли настає час. Невдале надсилання повторюється."""
        if self._planner.test_mode:
            return
        self._planner.propose_if_due()
        plan = self._planner.plan()
        if plan and plan.status == "proposed" and plan.message_id is None:
            await self.show_plan()

    async def _confirm(self, day: str, limit: int) -> str:
        confirmed = day == self._planner.today().isoformat() and self._planner.confirm(self._planner.today(), limit)
        await self._refresh_plan()
        return "План підтверджено" if confirmed else "Цей план уже не діє"

    async def _day_action(self, act: str, day: str) -> str:
        when = self._planner.today()
        if day != when.isoformat():
            return "Це план за інший день"
        changed = self._planner.pause(when) if act == "ps" else self._planner.resume(when)
        await self._refresh_plan()
        if act == "ps":
            return "Канал на паузі до завтра"
        if not changed:
            return "Паузи немає"
        return "Паузу завершено" if self._planner.test_mode else "Підтвердьте план ще раз"

    async def _pause(self, day: date) -> None:
        if day != self._planner.today():
            await self._say(f"Пауза за {day:%d.%m} уже минула. Щоб зупинити канал сьогодні, надішліть «Сьогодні пауза» ще раз.")
            return
        self._planner.pause(day)
        await self.show_plan()

    async def _pause_today(self) -> None:
        await self._pause(self._planner.today())

    async def _resume_today(self) -> None:
        if self._planner.resume(self._planner.today()):
            await self.show_plan()
        else:
            await self._say("Сьогодні паузи немає.")

    # --- команди ---

    async def _help(self) -> None:
        delay = self._cfg.test_delay_minutes
        await self._say(HELP.format(mode=HELP_TEST.format(delay) if self._planner.test_mode else HELP_SCHEDULE))

    async def _collect(self) -> None:
        if not self._sources.active:
            await self._say("Усі джерела вимкнено, збирати немає звідки. Увімкнути: /sources")
            return
        await self._say("Збираю новини…")
        summary = await self._collector.collect()
        if summary is None:
            await self._say("Збір уже триває.")
            return
        sent = await self.send_cards()
        text = f"Нових: {summary.new}. Відсіяно: {summary.filtered}. Показано: {sent}. Чекають показу: {len(self._collector.pending())}."
        if summary.failed:
            text += "\nНе відповіли: " + esc(", ".join(summary.failed))
        await self._say(text)

    async def _pending(self) -> None:
        waiting = self._store.with_status("sent", limit=10)
        for news in waiting:
            message = await self._send_card(news, await self._show_image(news, RETRY_TIMEOUT))
            self._store.set_message(news.id, message.message_id)
        await self._say(f"Без рішення: {self._store.count('sent')}. Ще не показано: {len(self._collector.pending())}.")

    async def _queue(self) -> None:
        queue = self._store.queue()
        if not queue:
            await self._say("Черга порожня.")
            return
        shown = queue[:20]
        lines = [f"{i}. {esc(n.title, 100)}\n{self._state(n)}" for i, n in enumerate(shown, 1)]
        if len(queue) > len(shown):
            lines.append(f"…і ще {len(queue) - len(shown)}")
        buttons = [button(f"Прибрати {i}", f"d:{n.id}") for i, n in enumerate(shown, 1)]
        await self._say("\n\n".join(lines), InlineKeyboardMarkup([buttons[i : i + 3] for i in range(0, len(buttons), 3)]))

    async def _filtered(self) -> None:
        items = self._store.with_status("filtered", newest=True, limit=20)
        lines = [
            f'<a href="{html.escape(n.link)}">{esc(n.title, 100)}</a> ({esc(n.source_name, 20)})\n{esc(n.filter_reason, 50)}'
            for n in items
        ]
        await self._say("\n\n".join(lines) or "Нічого не відсіяно.")

    async def _status(self) -> None:
        last = self._collector.last_run
        lines = [f"Останній збір: {local(last, '%d.%m %H:%M')}" if last else "Збору після запуску ще не було"]
        active = self._sources.active
        lines.append(f"Джерел увімкнено: {len(active)} із {len(self._sources.all)}")
        for source in active:
            since = self._store.source(source.id).failing_since
            if since:
                lines.append(f"⚠️ {esc(source.name)} не відповідає з {local(since, '%d.%m %H:%M')}")
        lines.append(f"У черзі: {len(self._store.queue())}. Без рішення: {self._store.count('sent')}")
        plan = self._planner.plan()
        if self._planner.test_mode:
            lines.append(f"🧪 Тестовий режим: {self._cfg.test_delay_minutes} хв")
            times = [n.planned_at for n in self._store.queue() if n.planned_at]
            if plan and plan.status == "paused":
                lines.append("Сьогодні: пауза")
            else:
                lines.append(f"Наступний вихід: {local(min(times), '%d.%m %H:%M')}" if times else "Виходів не заплановано")
        elif plan and plan.status == "confirmed":
            items = self._planner.preview()
            lines.append(f"Наступний вихід: {local(items[0][0])}" if items else "Сьогодні виходів більше немає")
        else:
            states = {None: "плану ще немає", "proposed": "план не підтверджено", "paused": "пауза"}
            lines.append("Сьогодні: " + states[plan.status if plan else None])
        await self._say("\n".join(lines))

    # --- джерела ---

    def _sources_view(self) -> tuple[str, InlineKeyboardMarkup]:
        lines, buttons = [], []
        active = self._sources.active
        for source in self._sources.all:
            name = esc(source.name, 40)
            if source not in active:
                lines.append(f"🚫 {name}: вимкнено")
                buttons.append(button(f"Увімкнути {cut(source.name, 40)}", f"s:{source.id}:1"))
                continue
            since = self._store.source(source.id).failing_since
            lines.append(f"⚠️ {name}: не відповідає з {local(since, '%d.%m %H:%M')}" if since else f"✅ {name}")
            buttons.append(button(f"Вимкнути {cut(source.name, 40)}", f"s:{source.id}:0"))
        text = f"Джерела каналу: увімкнено {len(active)} із {len(lines)}\n\n" + "\n".join(lines)
        if not active:
            text += "\n\n⚠️ Усі джерела вимкнено: нових новин не буде."
        return text, InlineKeyboardMarkup([buttons[i : i + 2] for i in range(0, len(buttons), 2)])

    async def _sources_command(self) -> None:
        await self._say(*self._sources_view())

    async def _switch_source(self, source_id: str, on: bool, message_id: int | None) -> str:
        source = self._sources.find(source_id)
        if source is None:
            answer = "Такого джерела вже немає"
        else:
            name = cut(source.name, 40)
            if not self._sources.switch(source, on):
                answer = f"{name}: уже {'ввімкнено' if on else 'вимкнено'}"
            else:
                log.info("Джерело %s %s", source.id, "увімкнено" if on else "вимкнено")
                answer = f"{name}: увімкнено, новини прийдуть з наступним збором" if on else f"{name}: вимкнено"
        await self._edit(message_id, *self._sources_view())
        return answer

    # --- сповіщення ---

    async def notify(self, news: News, outcome: Outcome, detail: str) -> None:
        title = f"«{esc(news.title, 150)}»"
        keyboard = None
        if outcome is Outcome.PUBLISHED:
            text = f"✅ Вийшла новина {title}{self._post_link(news)}"
            if detail:
                text += f"\n⚠️ {esc(detail)}"
        elif outcome is Outcome.UNCERTAIN:
            text = f"⚠️ Невідомо, чи вийшла новина {title}. Перевірте канал."
            keyboard = InlineKeyboardMarkup([[button("Вийшов", f"p:{news.id}"), button("Повторити", f"n:{news.id}")]])
        elif outcome is Outcome.BAD_CONTENT:
            text = f"❌ Новина {title} не може вийти: {esc(detail)}. Її вилучено з черги."
        elif outcome is Outcome.REFUSED:
            text = f"⚠️ Канал не прийняв новину {title}: {esc(detail)}. Вона лишилася в черзі. Перевірте права службового бота."
        else:
            text = f"⏰ Новина {title} не вийшла вчасно й лишилася в черзі."
        if self._planner.test_mode and outcome in (Outcome.REFUSED, Outcome.MISSED):
            text += f"\n{self._state(self._store.get(news.id))}"
        await self._say(text, keyboard)
        await self._edit(news.editor_message_id, self.card_text(news), self._card_keyboard(news))
        await self._refresh_plan()

    def _post_link(self, news: News) -> str:
        if isinstance(self._channel, str):
            return f"\nhttps://t.me/{self._channel[1:]}/{news.channel_message_id}"
        return ""

    async def report_uncertain(self) -> None:
        """Після запуску нагадує про пости з невідомою долею."""
        for news in self._store.with_status("uncertain"):
            await self.notify(news, Outcome.UNCERTAIN, "")

    async def report_broken_sources(self) -> None:
        for source, since in self._collector.broken_sources():
            await self._say(f"⚠️ Джерело {esc(source.name)} недоступне з {local(since, '%d.%m %H:%M')}.")
            self._store.mark_alerted(source.id)

    # --- надсилання ---

    async def _say(self, text: str, keyboard=None, *, quiet: bool = False, reply_to: int | None = None) -> Message:
        return await self._bot.send_message(
            chat_id=self._id,
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
            disable_notification=quiet,
            reply_parameters=ReplyParameters(reply_to, allow_sending_without_reply=True) if reply_to else None,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )

    async def _delete(self, message_id: int | None) -> None:
        if message_id is None:
            return
        try:
            await self._bot.delete_message(self._id, message_id)
        except TelegramError as e:
            log.info("Повідомлення не видалено: %s", type(e).__name__)

    async def _edit(self, message_id: int | None, text: str, keyboard: InlineKeyboardMarkup | None) -> None:
        if message_id is None:
            return
        try:
            await self._bot.edit_message_text(
                chat_id=self._id,
                message_id=message_id,
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        except TelegramError as e:
            # Без змін, видалене чи застаре повідомлення: стан у базі вже правильний.
            log.info("Повідомлення не оновлено: %s", type(e).__name__)
