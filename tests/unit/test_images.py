import asyncio
from io import BytesIO

import pytest
from PIL import Image

from ogn import images
from ogn.images import BadImage, to_jpeg


def picture(kind, mode="RGB", size=(60, 40), color="red"):
    out = BytesIO()
    Image.new(mode, size, color).save(out, kind)
    return out.getvalue()


def opened(data):
    image = Image.open(BytesIO(data))
    image.load()
    return image


@pytest.mark.parametrize("kind", ["AVIF", "WEBP", "GIF", "PNG"])
async def test_formats_become_jpeg(kind):
    result = opened(await to_jpeg(picture(kind)))
    assert (result.format, result.mode, result.size) == ("JPEG", "RGB", (60, 40))
    red, green, blue = result.getpixel((30, 20))
    assert red > 240 and green < 15 and blue < 15


async def test_transparency_becomes_white():
    result = opened(await to_jpeg(picture("PNG", "RGBA", color=(0, 0, 0, 0))))
    assert min(result.getpixel((30, 20))) > 250


async def test_large_side_is_reduced():
    assert opened(await to_jpeg(picture("PNG", size=(5120, 1000)))).size == (2560, 500)


async def test_bad_files(monkeypatch):
    for data in (b"", b"jpeg", picture("PNG")[:60]):
        with pytest.raises(BadImage):
            await to_jpeg(data)
    monkeypatch.setattr(images, "MAX_PIXELS", 60 * 40 - 1)
    with pytest.raises(BadImage):
        await to_jpeg(picture("PNG"))


async def test_parallel_conversions():
    results = await asyncio.gather(*(to_jpeg(picture("WEBP")) for _ in range(3)))
    assert all(opened(r).format == "JPEG" for r in results)
