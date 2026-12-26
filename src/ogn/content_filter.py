"""Відсів чорних тем і неукраїнського тексту (FR-010 – FR-013)."""

import re
from collections.abc import Iterable

from ogn.config import Rule
from ogn.text import normalize

NOT_UKRAINIAN = "Не українською"
_LETTER = re.compile(r"[^\W\d_]")
_CYRILLIC = re.compile(r"[\u0400-\u04ff]")


def _compile(pattern: str) -> re.Pattern[str]:
    parts = []
    for word in pattern.split():
        head = r"\w*" if word.startswith("*") else ""
        tail = r"\w*" if word.endswith("*") else ""
        parts.append(head + re.escape(word.strip("*")) + tail)
    return re.compile(r"(?<!\w)" + r"\s+".join(parts) + r"(?!\w)")


def is_ukrainian(text: str) -> bool:
    text = normalize(text)
    letters = _LETTER.findall(text)
    if not letters or re.search("[ыэъё]", text):
        return False
    if len(_CYRILLIC.findall(text)) / len(letters) < 0.6:
        return False
    return len(letters) < 20 or re.search("[іїєґ]", text) is not None


class ContentFilter:
    def __init__(self, rules: Iterable[Rule]) -> None:
        self._rules = [(r.reason, set(r.categories), [_compile(p) for p in r.patterns]) for r in rules]

    def reject_reason(self, title: str, summary: str, categories: Iterable[str]) -> str | None:
        """Причина відсіву за даними стрічки або None."""
        if not is_ukrainian(f"{title}\n{summary}"):
            return NOT_UKRAINIAN
        names = [normalize(c) for c in categories]
        # Розділювач не дає багатослівному шаблону збігтися на межі полів.
        text = " | ".join([normalize(title), normalize(summary), *names])
        for reason, black, patterns in self._rules:
            if hit := next((n for n in names if n in black), None):
                return f"{reason}: категорія «{hit}»"
            for p in patterns:
                if m := p.search(text):
                    return f"{reason}: «{m.group()}»"
        return None

    def black_terms(self, article: str, limit: int = 8) -> tuple[str, ...]:
        """Заборонені слова з тексту статті, у порядку появи."""
        text = normalize(article)
        hits = sorted((m.start(), m.group()) for _, _, ps in self._rules for p in ps for m in p.finditer(text))
        return tuple(dict.fromkeys(word for _, word in hits))[:limit]
