"""SQLite: новини, черга, план дня, стан джерел (data-model.md)."""

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from ogn.config import KYIV

SCHEMA = """
CREATE TABLE IF NOT EXISTS news (
    id INTEGER PRIMARY KEY,
    link TEXT NOT NULL CHECK (link LIKE 'http://%' OR link LIKE 'https://%'),
    link_key TEXT NOT NULL UNIQUE,
    source_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    title TEXT NOT NULL CHECK (trim(title) <> ''),
    summary TEXT NOT NULL DEFAULT '',
    categories TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(categories)),
    published_at TEXT,
    collected_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('skipped','filtered','pending','sent','rejected',
                                           'queued','publishing','uncertain','published')),
    filter_reason TEXT CHECK (status <> 'filtered' OR filter_reason IS NOT NULL),
    article_check TEXT CHECK (article_check IN ('clean','warning','unavailable')
                              AND (article_check IS NULL) = (status IN ('filtered','skipped'))),
    article_terms TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(article_terms)),
    rubric TEXT CHECK (rubric IS NOT NULL OR status IN ('filtered','skipped')),
    editor_note TEXT CHECK (length(editor_note) <= 500),
    editor_message_id INTEGER,
    queue_pos INTEGER CHECK (queue_pos IS NOT NULL OR status <> 'queued'),
    planned_at TEXT UNIQUE CHECK (planned_at IS NULL OR
                                  status IN ('queued','publishing','uncertain','published')),
    channel_message_id INTEGER UNIQUE,
    posted_at TEXT
);
CREATE INDEX IF NOT EXISTS news_status ON news (status, queue_pos);
CREATE TABLE IF NOT EXISTS day_plan (
    day TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('proposed','confirmed','paused')),
    post_limit INTEGER NOT NULL CHECK (post_limit BETWEEN 1 AND 8),
    message_id INTEGER
);
CREATE TABLE IF NOT EXISTS source_state (
    source_id TEXT PRIMARY KEY,
    first_run_done INTEGER NOT NULL DEFAULT 0 CHECK (first_run_done IN (0, 1)),
    last_success_at TEXT,
    failing_since TEXT,
    alerted INTEGER NOT NULL DEFAULT 0 CHECK (alerted IN (0, 1))
);
CREATE TABLE IF NOT EXISTS app_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""
# Поля, додані після першого випуску: так їх отримують і нова, і наявна база.
_ADDED_COLUMNS = {
    "news": {
        "image_url": "TEXT CHECK (image_url LIKE 'http://%' OR image_url LIKE 'https://%')",
        "image_file_id": "TEXT",
        "image_off": "INTEGER NOT NULL DEFAULT 0 CHECK (image_off IN (0, 1))",
        "approved_at": "TEXT",
        "image_issue": "TEXT CHECK (image_issue IN ('missing','download','telegram'))",
    },
    "source_state": {
        "enabled": "INTEGER CHECK (enabled IN (0, 1))",
    },
}
_TRACKING = {"fbclid", "gclid"}
_CONFIRMED = "EXISTS (SELECT 1 FROM day_plan WHERE day = ? AND status = 'confirmed')"
_NOT_PAUSED = "NOT EXISTS (SELECT 1 FROM day_plan WHERE day = ? AND status = 'paused')"


@dataclass(frozen=True)
class NewItem:
    link: str
    source_id: str
    source_name: str
    title: str
    summary: str = ""
    categories: tuple[str, ...] = ()
    published_at: datetime | None = None
    status: str = "pending"
    filter_reason: str | None = None
    article_check: str | None = None
    article_terms: tuple[str, ...] = ()
    rubric: str | None = None
    image_url: str | None = None


@dataclass(frozen=True)
class News:
    id: int
    link: str
    link_key: str
    source_id: str
    source_name: str
    title: str
    summary: str
    categories: tuple[str, ...]
    published_at: datetime | None
    collected_at: datetime
    status: str
    filter_reason: str | None
    article_check: str | None
    article_terms: tuple[str, ...]
    rubric: str | None
    editor_note: str | None
    editor_message_id: int | None
    queue_pos: int | None
    planned_at: datetime | None
    channel_message_id: int | None
    posted_at: datetime | None
    image_url: str | None
    image_file_id: str | None
    image_off: bool
    approved_at: datetime | None
    image_issue: str | None


@dataclass(frozen=True)
class DayPlan:
    day: date
    status: str
    post_limit: int
    message_id: int | None


@dataclass(frozen=True)
class SourceState:
    source_id: str
    first_run_done: bool = False
    last_success_at: datetime | None = None
    failing_since: datetime | None = None
    alerted: bool = False
    enabled: bool | None = None  # вибір редактора; None — діють налаштування


def link_key(link: str) -> str:
    url = urlsplit(link.strip())
    host = (url.hostname or "").removeprefix("www.")
    if url.port and url.port not in (80, 443):
        host += f":{url.port}"
    query = [
        (k, v)
        for k, v in parse_qsl(url.query, keep_blank_values=True)
        if k not in _TRACKING and not k.startswith("utm_")
    ]
    return host + url.path.rstrip("/") + (f"?{urlencode(query)}" if query else "")


def _ts(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat(timespec="seconds") if value else None


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime(day.year, day.month, day.day, tzinfo=KYIV)
    after = day + timedelta(days=1)
    return start, datetime(after.year, after.month, after.day, tzinfo=KYIV)


class Store:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA synchronous = FULL")
        self._db.executescript(SCHEMA)
        for table, columns in _ADDED_COLUMNS.items():
            present = {row["name"] for row in self._db.execute(f"PRAGMA table_info({table})")}
            for name, kind in columns.items():
                if name not in present:
                    self._db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def _tx(self):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield self._db
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    def backup_to(self, path: Path) -> None:
        target = sqlite3.connect(path)
        try:
            self._db.backup(target)
        finally:
            target.close()

    # --- новини ---

    @staticmethod
    def _news(row: sqlite3.Row) -> News:
        data = dict(row)
        for key in ("published_at", "collected_at", "planned_at", "posted_at", "approved_at"):
            data[key] = _dt(data[key])
        for key in ("categories", "article_terms"):
            data[key] = tuple(json.loads(data[key]))
        data["image_off"] = bool(data["image_off"])
        return News(**data)

    def known(self, link: str) -> bool:
        return self._db.execute("SELECT 1 FROM news WHERE link_key = ?", (link_key(link),)).fetchone() is not None

    def add(self, item: NewItem, now: datetime) -> int | None:
        """Додає новину; None, якщо таке посилання вже є."""
        cur = self._db.execute(
            """INSERT INTO news (link, link_key, source_id, source_name, title, summary, categories,
                   published_at, collected_at, status, filter_reason, article_check, article_terms, rubric, image_url)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT (link_key) DO NOTHING""",
            (
                item.link, link_key(item.link), item.source_id, item.source_name, item.title, item.summary,
                json.dumps(item.categories, ensure_ascii=False), _ts(item.published_at), _ts(now), item.status,
                item.filter_reason, item.article_check, json.dumps(item.article_terms, ensure_ascii=False),
                item.rubric, item.image_url,
            ),
        )
        return cur.lastrowid if cur.rowcount == 1 else None

    def get(self, news_id: int) -> News | None:
        row = self._db.execute("SELECT * FROM news WHERE id = ?", (news_id,)).fetchone()
        return self._news(row) if row else None

    def with_status(self, status: str, *, newest: bool = False, limit: int = -1) -> list[News]:
        order = "DESC" if newest else "ASC"
        rows = self._db.execute(
            f"SELECT * FROM news WHERE status = ? ORDER BY id {order} LIMIT ?", (status, limit)
        )
        return [self._news(r) for r in rows]

    def count(self, status: str) -> int:
        return self._db.execute("SELECT count(*) FROM news WHERE status = ?", (status,)).fetchone()[0]

    def _move(self, news_id: int, source: str, target: str, extra: str = "", params: tuple = ()) -> bool:
        cur = self._db.execute(
            f"UPDATE news SET status = ?{extra} WHERE id = ? AND status = ?", (target, *params, news_id, source)
        )
        return cur.rowcount == 1

    def mark_sent(self, news_id: int, message_id: int) -> bool:
        return self._move(news_id, "pending", "sent", ", editor_message_id = ?", (message_id,))

    def set_message(self, news_id: int, message_id: int) -> None:
        self._db.execute("UPDATE news SET editor_message_id = ? WHERE id = ?", (message_id, news_id))

    def set_rubric(self, news_id: int, rubric: str) -> bool:
        cur = self._db.execute(
            "UPDATE news SET rubric = ? WHERE id = ? AND status IN ('sent','queued')", (rubric, news_id)
        )
        return cur.rowcount == 1

    def set_note(self, news_id: int, note: str) -> bool:
        cur = self._db.execute(
            "UPDATE news SET editor_note = ? WHERE id = ? AND status IN ('sent','queued')", (note, news_id)
        )
        return cur.rowcount == 1

    def set_image(self, news_id: int, file_id: str) -> None:
        """Запам'ятовує файл, який побачив редактор."""
        self._db.execute("UPDATE news SET image_file_id = ?, image_issue = NULL WHERE id = ?", (file_id, news_id))

    def set_image_url(self, news_id: int, url: str) -> None:
        self._db.execute("UPDATE news SET image_url = ? WHERE id = ?", (url, news_id))

    def forget_image(self, news_id: int) -> None:
        """Файл більше не відкривається: редактор його не бачить, тож у канал він не піде."""
        self._db.execute("UPDATE news SET image_file_id = NULL WHERE id = ?", (news_id,))

    def set_image_issue(self, news_id: int, issue: str | None) -> None:
        self._db.execute("UPDATE news SET image_issue = ? WHERE id = ?", (issue, news_id))

    def set_image_off(self, news_id: int, off: bool) -> bool:
        cur = self._db.execute(
            """UPDATE news SET image_off = ? WHERE id = ? AND status IN ('sent','queued')
               AND image_file_id IS NOT NULL""",
            (int(off), news_id),
        )
        return cur.rowcount == 1

    def approve(self, news_id: int, now: datetime | None = None) -> bool:
        return self._move(
            news_id, "sent", "queued",
            ", approved_at = ?, queue_pos = (SELECT coalesce(max(queue_pos), 0) + 1 FROM news)", (_ts(now),),
        )

    def reject(self, news_id: int) -> bool:
        return self._move(news_id, "sent", "rejected")

    def remove_from_queue(self, news_id: int) -> bool:
        return self._move(news_id, "queued", "rejected", ", planned_at = NULL")

    def queue(self) -> list[News]:
        rows = self._db.execute("SELECT * FROM news WHERE status = 'queued' ORDER BY queue_pos")
        return [self._news(r) for r in rows]

    # --- публікація ---

    def due(self, now: datetime) -> list[News]:
        rows = self._db.execute(
            "SELECT * FROM news WHERE status = 'queued' AND planned_at <= ? ORDER BY planned_at", (_ts(now),)
        )
        return [self._news(r) for r in rows]

    def begin_publishing(self, news_id: int, day: date, *, need_plan: bool = True) -> bool:
        """Займає новину, лише якщо день підтверджено саме зараз; без плану — якщо немає паузи."""
        allowed = _CONFIRMED if need_plan else _NOT_PAUSED
        cur = self._db.execute(
            f"""UPDATE news SET status = 'publishing' WHERE id = ? AND status = 'queued'
                AND planned_at IS NOT NULL AND {allowed}""",
            (news_id, day.isoformat()),
        )
        return cur.rowcount == 1

    def mark_published(self, news_id: int, message_id: int, now: datetime) -> bool:
        return self._move(
            news_id, "publishing", "published", ", channel_message_id = ?, posted_at = ?", (message_id, _ts(now))
        )

    def requeue(self, news_id: int, *, keep_time: bool) -> bool:
        return self._move(news_id, "publishing", "queued", "" if keep_time else ", planned_at = NULL")

    def refuse_content(self, news_id: int) -> bool:
        return self._move(news_id, "publishing", "rejected", ", planned_at = NULL")

    def mark_uncertain(self, news_id: int) -> bool:
        return self._move(news_id, "publishing", "uncertain")

    def recover_publishing(self) -> None:
        self._db.execute("UPDATE news SET status = 'uncertain' WHERE status = 'publishing'")

    def confirm_published(self, news_id: int, now: datetime) -> bool:
        return self._move(news_id, "uncertain", "published", ", posted_at = coalesce(planned_at, ?)", (_ts(now),))

    def retry_uncertain(self, news_id: int) -> bool:
        return self._move(news_id, "uncertain", "queued", ", planned_at = NULL")

    # --- план дня ---

    def plan(self, day: date) -> DayPlan | None:
        row = self._db.execute("SELECT * FROM day_plan WHERE day = ?", (day.isoformat(),)).fetchone()
        return DayPlan(date.fromisoformat(row["day"]), row["status"], row["post_limit"], row["message_id"]) if row else None

    def propose(self, day: date, limit: int) -> bool:
        cur = self._db.execute(
            "INSERT INTO day_plan (day, status, post_limit) VALUES (?, 'proposed', ?) ON CONFLICT DO NOTHING",
            (day.isoformat(), limit),
        )
        return cur.rowcount == 1

    def set_plan_message(self, day: date, message_id: int) -> None:
        self._db.execute("UPDATE day_plan SET message_id = ? WHERE day = ?", (message_id, day.isoformat()))

    def confirm(self, day: date, limit: int, times: dict[int, datetime]) -> bool:
        with self._tx() as db:
            cur = db.execute(
                "UPDATE day_plan SET status = 'confirmed', post_limit = ? WHERE day = ? AND status = 'proposed'",
                (limit, day.isoformat()),
            )
            if cur.rowcount != 1:
                return False
            self._assign(times)
            return True

    def assign(self, day: date, times: dict[int, datetime], *, need_plan: bool = True) -> None:
        """Дає час новинам, лише якщо день усе ще підтверджено; без плану — якщо немає паузи."""
        with self._tx() as db:
            if db.execute(f"SELECT {_CONFIRMED if need_plan else _NOT_PAUSED}", (day.isoformat(),)).fetchone()[0]:
                self._assign(times)

    def _assign(self, times: dict[int, datetime]) -> None:
        for news_id, when in times.items():
            self._db.execute(
                "UPDATE news SET planned_at = ? WHERE id = ? AND status = 'queued' AND planned_at IS NULL",
                (_ts(when), news_id),
            )

    def pause(self, day: date, limit: int, *, whole_queue: bool = False) -> bool:
        """Зупиняє день; діє й до того, як з'явився план. `whole_queue` знімає час і з пізніших новин."""
        with self._tx() as db:
            cur = db.execute(
                """INSERT INTO day_plan (day, status, post_limit) VALUES (?, 'paused', ?)
                   ON CONFLICT (day) DO UPDATE SET status = 'paused' WHERE status <> 'paused'""",
                (day.isoformat(), limit),
            )
            if whole_queue:
                self._clear_times()
            else:
                start, end = day_bounds(day)
                db.execute(
                    "UPDATE news SET planned_at = NULL WHERE status = 'queued' AND planned_at >= ? AND planned_at < ?",
                    (_ts(start), _ts(end)),
                )
            return cur.rowcount == 1

    def _clear_times(self) -> None:
        self._db.execute("UPDATE news SET planned_at = NULL WHERE status = 'queued'")

    def switch_mode(self, mode: str, today: date) -> bool:
        """Запам'ятовує режим виходу; якщо він змінився, скидає призначений час."""
        with self._tx() as db:
            row = db.execute("SELECT value FROM app_state WHERE key = 'release_mode'").fetchone()
            if mode == (row["value"] if row else "schedule"):
                return False
            db.execute(
                """INSERT INTO app_state (key, value) VALUES ('release_mode', ?)
                   ON CONFLICT (key) DO UPDATE SET value = excluded.value""",
                (mode,),
            )
            self._clear_times()
            if mode == "schedule":
                # Тестові пости не займають годин розкладу, а план знову потребує підтвердження.
                start, end = day_bounds(today)
                db.execute(
                    "UPDATE news SET planned_at = NULL WHERE status = 'published' AND planned_at >= ? AND planned_at < ?",
                    (_ts(start), _ts(end)),
                )
                db.execute(
                    "UPDATE day_plan SET status = 'proposed', message_id = NULL WHERE day = ? AND status <> 'paused'",
                    (today.isoformat(),),
                )
            return True

    def resume(self, day: date) -> bool:
        cur = self._db.execute(
            "UPDATE day_plan SET status = 'proposed' WHERE day = ? AND status = 'paused'", (day.isoformat(),)
        )
        return cur.rowcount == 1

    def clear_overdue(self, before: datetime) -> list[News]:
        """Знімає час із прострочених новин; місце в черзі лишається."""
        with self._tx() as db:
            late = [n for n in self.due(before) if n.planned_at < before]
            for n in late:
                db.execute("UPDATE news SET planned_at = NULL WHERE id = ?", (n.id,))
            return late

    def planned_times(self, day: date) -> list[datetime]:
        """Зайнятий час дня, разом із тим, що вже вийшло."""
        start, end = day_bounds(day)
        rows = self._db.execute(
            "SELECT planned_at FROM news WHERE planned_at >= ? AND planned_at < ? ORDER BY planned_at",
            (_ts(start), _ts(end)),
        )
        return [_dt(r[0]) for r in rows]

    def times_after(self, moment: datetime) -> list[datetime]:
        rows = self._db.execute("SELECT planned_at FROM news WHERE planned_at > ?", (_ts(moment),))
        return [_dt(r[0]) for r in rows]

    # --- джерела ---

    def source(self, source_id: str) -> SourceState:
        row = self._db.execute("SELECT * FROM source_state WHERE source_id = ?", (source_id,)).fetchone()
        if not row:
            return SourceState(source_id)
        return SourceState(
            source_id, bool(row["first_run_done"]), _dt(row["last_success_at"]), _dt(row["failing_since"]),
            bool(row["alerted"]), None if row["enabled"] is None else bool(row["enabled"]),
        )

    def switch_source(self, source_id: str, on: bool, *, default: bool) -> bool:
        """Записує вибір редактора; False, якщо джерело вже в цьому стані. `default` — стан із налаштувань."""
        with self._tx() as db:
            choice = self.source(source_id).enabled
            if on == (default if choice is None else choice):
                return False
            db.execute(
                """INSERT INTO source_state (source_id, enabled) VALUES (?, ?)
                   ON CONFLICT (source_id) DO UPDATE SET enabled = excluded.enabled""",
                (source_id, int(on)),
            )
            if on:
                # Джерело повертається як нове: лише свіжі новини, відлік збою заново.
                db.execute(
                    "UPDATE source_state SET first_run_done = 0, failing_since = NULL, alerted = 0 WHERE source_id = ?",
                    (source_id,),
                )
            return True

    def source_succeeded(self, source_id: str, now: datetime) -> None:
        self._db.execute(
            """INSERT INTO source_state (source_id, first_run_done, last_success_at) VALUES (?, 1, ?)
               ON CONFLICT (source_id) DO UPDATE SET first_run_done = 1,
                   last_success_at = excluded.last_success_at, failing_since = NULL, alerted = 0""",
            (source_id, _ts(now)),
        )

    def source_failed(self, source_id: str, now: datetime) -> None:
        self._db.execute(
            """INSERT INTO source_state (source_id, failing_since) VALUES (?, ?)
               ON CONFLICT (source_id) DO UPDATE SET failing_since = coalesce(failing_since, excluded.failing_since)""",
            (source_id, _ts(now)),
        )

    def mark_alerted(self, source_id: str) -> None:
        self._db.execute("UPDATE source_state SET alerted = 1 WHERE source_id = ?", (source_id,))
