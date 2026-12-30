"""Запуск: uv run python -m ogn"""

import asyncio
import logging
import sys
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import httpx
from telegram import Update
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters

from ogn.article import USER_AGENT, ArticleChecker, find_image, load_image
from ogn.backup import send_backup
from ogn.collector import Collector
from ogn.config import KYIV, Config, ConfigError, Secrets, load_config, parse_secrets, read_env
from ogn.content_filter import ContentFilter
from ogn.editor import Editor
from ogn.logging_setup import setup_logging
from ogn.planner import DayPlanner
from ogn.publisher import Publisher
from ogn.sources import Sources
from ogn.store import Store

log = logging.getLogger("ogn")


def utc_now() -> datetime:
    return datetime.now(UTC)


def build(cfg: Config, secrets: Secrets) -> Application:
    store = Store(secrets.db_path)
    sources = Sources(cfg, store)
    client = httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": USER_AGENT})
    content_filter = ContentFilter(cfg.rules)
    planner = DayPlanner(store, cfg, utc_now)
    collector = Collector(client, store, cfg, sources, content_filter, ArticleChecker(client, content_filter), utc_now)

    async def collect(_: ContextTypes.DEFAULT_TYPE) -> None:
        if await collector.collect() is not None:
            await editor.send_cards()
            await editor.report_broken_sources()

    async def every_minute(_: ContextTypes.DEFAULT_TYPE) -> None:
        try:
            await editor.morning()
        finally:
            await publisher.tick()

    async def backup(_: ContextTypes.DEFAULT_TYPE) -> None:
        await send_backup(app.bot, secrets.editor_id, store, utc_now())

    async def started(app: Application) -> None:
        store.recover_publishing()
        planner.apply_mode()
        # Затримка дає спершу отримати повідомлення, надіслані під час простою, зокрема паузу.
        app.job_queue.run_repeating(every_minute, interval=60, first=20, job_kwargs={"misfire_grace_time": 30})
        app.job_queue.run_repeating(collect, interval=timedelta(minutes=cfg.interval_minutes), first=30, job_kwargs={"misfire_grace_time": 300})
        app.job_queue.run_daily(backup, time=cfg.backup_at.replace(tzinfo=KYIV), job_kwargs={"misfire_grace_time": 3600})
        app.job_queue.run_once(lambda _: editor.report_uncertain(), when=5)
        mode = f"тестовий, вихід через {cfg.test_delay_minutes} хв" if planner.test_mode else "за розкладом"
        log.info("Запущено: джерел %d, режим %s", len(sources.active), mode)

    async def stopped(_: Application) -> None:
        await client.aclose()
        store.close()

    async def failed(_: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        log.error("Помилка обробки", exc_info=context.error)

    app = Application.builder().token(secrets.bot_token).post_init(started).post_shutdown(stopped).build()
    editor = Editor(
        app.bot, secrets.editor_id, secrets.channel_id, store, cfg, sources, planner, collector, utc_now,
        partial(load_image, client), partial(find_image, client),
    )
    publisher = Publisher(app.bot, secrets.channel_id, store, planner, cfg, utc_now, editor.notify)
    app.add_handler(MessageHandler(filters.TEXT, editor.on_message))
    app.add_handler(CallbackQueryHandler(editor.on_callback))
    app.add_error_handler(failed)
    return app


def main() -> int:
    try:
        cfg = load_config(Path("config/channel.toml"))
        secrets = parse_secrets(read_env(Path(".env")))
    except ConfigError as e:
        print(f"Помилка налаштувань. {e}", file=sys.stderr)
        return 2
    setup_logging(secrets.bot_token)
    asyncio.set_event_loop(asyncio.new_event_loop())
    build(cfg, secrets).run_polling(allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY])
    return 0


if __name__ == "__main__":
    sys.exit(main())
