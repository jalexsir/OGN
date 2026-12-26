"""Спільне зведення тексту до вигляду, придатного для порівняння."""

import re
import unicodedata

_APOSTROPHES = str.maketrans({c: "'" for c in "’ʼ‘`´′"})


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text.replace("\u0301", "").replace("\u00ad", ""))
    return re.sub(r"\s+", " ", text.translate(_APOSTROPHES).casefold()).strip()
