"""Чинний стан джерел: налаштування і вибір редактора (003, data-model.md)."""

from ogn.config import Config, Source
from ogn.store import Store


class Sources:
    def __init__(self, cfg: Config, store: Store) -> None:
        self.all = cfg.sources
        self._store = store

    @property
    def active(self) -> tuple[Source, ...]:
        return tuple(s for s in self.all if self.is_on(s))

    def is_on(self, source: Source) -> bool:
        choice = self._store.source(source.id).enabled
        return source.enabled if choice is None else choice

    def find(self, source_id: str) -> Source | None:
        return next((s for s in self.all if s.id == source_id), None)

    def muted(self, source_id: str) -> bool:
        """Чи притримувати ще не показані новини; джерело, вилучене з налаштувань, їх не притримує."""
        source = self.find(source_id)
        return source is not None and not self.is_on(source)

    def switch(self, source: Source, on: bool) -> bool:
        """Записує вибір редактора; False, якщо джерело вже в цьому стані."""
        return self._store.switch_source(source.id, on, default=source.enabled)
