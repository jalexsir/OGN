"""Щоденна копія бази у приватний чат редактора."""

import tempfile
from datetime import datetime
from pathlib import Path

from telegram import Bot

from ogn.config import KYIV
from ogn.store import Store


async def send_backup(bot: Bot, editor_id: int, store: Store, now: datetime) -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"ogn-{now.astimezone(KYIV):%Y-%m-%d}.db"
        store.backup_to(path)
        await bot.send_document(
            chat_id=editor_id,
            document=path.read_bytes(),
            filename=path.name,
            caption="Копія бази каналу",
            disable_notification=True,
        )
