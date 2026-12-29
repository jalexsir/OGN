"""Перетворення картинок, яких Telegram не приймає (002, research.md R5). Зображення не змінюється."""

import asyncio
from io import BytesIO

from PIL import Image, ImageOps

MAX_PIXELS = 40_000_000  # більше не вміщується в пам'ять невеликого сервера
MAX_SIDE = 2560
_slot = asyncio.Semaphore(1)


class BadImage(ValueError):
    pass


def _convert(data: bytes) -> bytes:
    try:
        with Image.open(BytesIO(data)) as source:
            if source.width * source.height > MAX_PIXELS:
                raise BadImage("картинка завелика")
            image = ImageOps.exif_transpose(source).convert("RGBA")
        image.thumbnail((MAX_SIDE, MAX_SIDE))
        page = Image.new("RGB", image.size, "white")
        page.paste(image, mask=image.getchannel("A"))
        out = BytesIO()
        page.save(out, "JPEG", quality=90)
        return out.getvalue()
    except BadImage:
        raise
    except Exception as e:  # пошкоджений файл дає різні винятки залежно від формату
        raise BadImage(f"файл не прочитано: {type(e).__name__}") from e


async def to_jpeg(data: bytes) -> bytes:
    async with _slot:
        return await asyncio.to_thread(_convert, data)
