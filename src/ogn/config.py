"""Читання й перевірка налаштувань (contracts/configuration.md)."""

import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from ogn.text import normalize

KYIV = ZoneInfo("Europe/Kyiv")
MAX_POSTS_PER_DAY = 8
_PATTERN = re.compile(r"\*?[^\s*]+\*?(?: \*?[^\s*]+\*?)*")


class ConfigError(Exception):
    """Помилка налаштувань. Текст не містить значень секретів."""


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    url: str
    enabled: bool  # початковий стан; чинний визначає Sources
    max_per_run: int
    default_rubric: str
    images: bool = True
    link_host: str | None = None  # лише новини цього сайту та його піддоменів

    def owns(self, link: str) -> bool:
        if self.link_host is None:
            return True
        try:
            host = urlsplit(link).hostname or ""
        except ValueError:
            return False
        return host == self.link_host or host.endswith("." + self.link_host)


@dataclass(frozen=True)
class Rubric:
    key: str
    emoji: str
    name: str
    hashtag: str
    categories: tuple[str, ...]


@dataclass(frozen=True)
class Rule:
    reason: str
    categories: tuple[str, ...]
    patterns: tuple[str, ...]


@dataclass(frozen=True)
class Config:
    slots: tuple[time, ...]
    plan_at: time
    backup_at: time
    max_posts: int
    extended_until: time
    min_gap_minutes: int
    interval_minutes: int
    max_candidates: int
    first_run_hours: int
    sources: tuple[Source, ...]
    rubrics: tuple[Rubric, ...]
    rules: tuple[Rule, ...]
    # Затримка виходу після схвалення в тестовому режимі; None — діє розклад.
    test_delay_minutes: int | None = None

    def images_allowed(self, source_id: str) -> bool:
        """Чи можна показувати картинки джерела (FR-030); для вилученого джерела — ні."""
        return any(s.id == source_id and s.images for s in self.sources)

    def rubric(self, key: str) -> Rubric:
        return next(r for r in self.rubrics if r.key == key)

    def has_rubric(self, key: str) -> bool:
        return any(r.key == key for r in self.rubrics)


@dataclass(frozen=True)
class Secrets:
    bot_token: str = field(repr=False)
    editor_id: int
    channel_id: str | int
    db_path: Path


def _get(table: dict, key: str, kind: type, where: str):
    if key not in table:
        raise ConfigError(f"{where}.{key}: поле відсутнє")
    value = table[key]
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise ConfigError(f"{where}.{key}: неправильний тип")
    if kind is str and not value.strip():
        raise ConfigError(f"{where}.{key}: порожнє значення")
    return value


def _strings(table: dict, key: str, where: str, *, required: bool = True) -> tuple[str, ...]:
    if key not in table and not required:
        return ()
    value = _get(table, key, list, where)
    if not all(isinstance(v, str) and v.strip() for v in value):
        raise ConfigError(f"{where}.{key}: потрібен перелік непорожніх рядків")
    return tuple(value)


def _clock(value: object, where: str) -> time:
    if not isinstance(value, str) or not re.fullmatch(r"\d{2}:\d{2}", value):
        raise ConfigError(f"{where}: потрібен час у вигляді ГГ:ХХ")
    try:
        return time.fromisoformat(value)
    except ValueError:
        raise ConfigError(f"{where}: такого часу не існує") from None


def _range(value: int, low: int, high: int | None, where: str) -> int:
    if value < low or (high is not None and value > high):
        raise ConfigError(f"{where}: поза дозволеними межами")
    return value


def _unique(values: list[str], where: str) -> None:
    if len(set(values)) != len(values):
        raise ConfigError(f"{where}: значення повторюються")


def minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def parse_config(raw: dict) -> Config:
    sch = _get(raw, "schedule", dict, "config")
    col = _get(raw, "collection", dict, "config")

    slots = tuple(_clock(v, "schedule.slots") for v in _get(sch, "slots", list, "schedule"))
    if not slots:
        raise ConfigError("schedule.slots: потрібна хоча б одна година")
    if len(set(slots)) != len(slots):
        raise ConfigError("schedule.slots: години повторюються")
    slots = tuple(sorted(slots))
    if slots[0] < time(9) or slots[-1] >= time(22):
        raise ConfigError("schedule.slots: години мають бути від 09:00 до 22:00")

    plan_at = _clock(_get(sch, "plan_at", str, "schedule"), "schedule.plan_at")
    if plan_at >= slots[0]:
        raise ConfigError("schedule.plan_at: план має приходити раніше за перший вихід")
    max_posts = _range(_get(sch, "max_posts", int, "schedule"), len(slots), MAX_POSTS_PER_DAY, "schedule.max_posts")
    until = _clock(_get(sch, "extended_until", str, "schedule"), "schedule.extended_until")
    if until >= time(22) or until < slots[-1]:
        raise ConfigError("schedule.extended_until: має бути від останньої години виходу до 22:00")
    gap = _range(_get(sch, "min_gap_minutes", int, "schedule"), 1, None, "schedule.min_gap_minutes")
    if max_posts > len(slots) and (minutes(until) - minutes(slots[0])) // (max_posts - 1) < gap:
        raise ConfigError("schedule.max_posts: стільки новин не вміщується з таким проміжком")

    test_delay = None
    if "test_mode" in raw:
        test = {"delay_minutes": 15} | _get(raw, "test_mode", dict, "config")
        delay = _range(_get(test, "delay_minutes", int, "test_mode"), 1, 120, "test_mode.delay_minutes")
        test_delay = delay if _get(test, "enabled", bool, "test_mode") else None

    rubrics = []
    for i, r in enumerate(_get(raw, "rubrics", list, "config")):
        where = f"rubrics[{i}]"
        rubric = Rubric(
            key=_get(r, "key", str, where),
            emoji=_get(r, "emoji", str, where),
            name=_get(r, "name", str, where),
            hashtag=_get(r, "hashtag", str, where),
            categories=tuple(normalize(c) for c in _strings(r, "categories", where, required=False)),
        )
        if not re.fullmatch(r"[a-z0-9_]{1,20}", rubric.key):
            raise ConfigError(f"{where}.key: лише малі латинські літери, цифри та _")
        if not re.fullmatch(r"\w+", rubric.hashtag):
            raise ConfigError(f"{where}.hashtag: лише літери, цифри та _")
        rubrics.append(rubric)
    _unique([r.key for r in rubrics], "rubrics.key")

    sources = []
    for i, s in enumerate(_get(raw, "sources", list, "config")):
        where = f"sources[{i}]"
        source = Source(
            id=_get(s, "id", str, where),
            name=_get(s, "name", str, where),
            url=_get(s, "url", str, where),
            enabled=_get(s, "enabled", bool, where),
            max_per_run=_range(_get(s, "max_per_run", int, where), 1, None, f"{where}.max_per_run"),
            default_rubric=_get(s, "default_rubric", str, where),
            images=_get({"images": True} | s, "images", bool, where),
            link_host=_get(s, "link_host", str, where) if "link_host" in s else None,
        )
        if not re.fullmatch(r"[a-z0-9_]{1,40}", source.id):
            raise ConfigError(f"{where}.id: до 40 символів, лише малі латинські літери, цифри та _")
        if source.link_host and not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", source.link_host):
            raise ConfigError(f"{where}.link_host: потрібен домен малими літерами, без схеми та шляху")
        url = urlsplit(source.url)
        if url.scheme not in ("http", "https") or not url.hostname:
            raise ConfigError(f"{where}.url: потрібна адреса http(s)")
        if source.default_rubric not in {r.key for r in rubrics}:
            raise ConfigError(f"{where}.default_rubric: такої рубрики немає")
        sources.append(source)
    _unique([s.id for s in sources], "sources.id")

    rules = []
    for i, r in enumerate(_get(raw, "rules", list, "config")):
        where = f"rules[{i}]"
        rule = Rule(
            reason=_get(r, "reason", str, where),
            categories=tuple(normalize(c) for c in _strings(r, "categories", where)),
            patterns=tuple(normalize(p) for p in _strings(r, "patterns", where)),
        )
        for p in rule.patterns:
            if not _PATTERN.fullmatch(p):
                raise ConfigError(f"{where}.patterns: неправильний шаблон «{p}»")
        if not rule.categories and not rule.patterns:
            raise ConfigError(f"{where}: правило порожнє")
        rules.append(rule)
    _unique([r.reason for r in rules], "rules.reason")

    if not any(s.enabled for s in sources):
        raise ConfigError("sources: потрібне хоча б одне активне джерело")
    if not rubrics:
        raise ConfigError("rubrics: потрібна хоча б одна рубрика")
    if not rules:
        raise ConfigError("rules: потрібне хоча б одне правило")

    return Config(
        slots=slots,
        plan_at=plan_at,
        backup_at=_clock(_get(sch, "backup_at", str, "schedule"), "schedule.backup_at"),
        max_posts=max_posts,
        extended_until=until,
        min_gap_minutes=gap,
        interval_minutes=_range(_get(col, "interval_minutes", int, "collection"), 5, 60, "collection.interval_minutes"),
        max_candidates=_range(_get(col, "max_candidates", int, "collection"), 1, 10, "collection.max_candidates"),
        first_run_hours=_range(_get(col, "first_run_hours", int, "collection"), 1, None, "collection.first_run_hours"),
        sources=tuple(sources),
        rubrics=tuple(rubrics),
        rules=tuple(rules),
        test_delay_minutes=test_delay,
    )


def load_config(path: Path) -> Config:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"{path}: файл не знайдено") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path}: не вдалося прочитати: {e}") from None
    return parse_config(raw)


def read_env(path: Path) -> dict[str, str]:
    """Значення з файлу .env; справжні змінні середовища мають перевагу."""
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("\"'")
    return values | {k: v for k, v in os.environ.items() if v}


def parse_secrets(env: Mapping[str, str]) -> Secrets:
    token = env.get("BOT_TOKEN", "")
    if not re.fullmatch(r"\d+:[\w-]{20,}", token):
        raise ConfigError("BOT_TOKEN: не задано або має неправильний вигляд")
    editor = env.get("EDITOR_ID", "")
    if not re.fullmatch(r"[1-9]\d*", editor):
        raise ConfigError("EDITOR_ID: потрібен числовий Telegram ID")
    channel = env.get("CHANNEL_ID", "")
    if not re.fullmatch(r"@[A-Za-z]\w{3,}|-\d+", channel):
        raise ConfigError("CHANNEL_ID: потрібен @username або числовий ID каналу")
    return Secrets(
        bot_token=token,
        editor_id=int(editor),
        channel_id=channel if channel.startswith("@") else int(channel),
        db_path=Path(env.get("DB_PATH") or "data/ogn.db"),
    )
