import pytest

from ogn.post import DESCRIPTION_LIMIT, NoDescription, PostTooLong, excerpt, post_image, render_post


def test_example(store, add, cfg):
    n = add(title="Понад 11 тисяч людей встановили рекорд", link="https://shotam.info/a?b=1&c=2")
    assert render_post(store.get(n), cfg.rubric("people")) == (
        "💡 <b>Понад 11 тисяч людей встановили рекорд</b>\n\n"
        "Короткий опис.\n\n"
        'Читати: <a href="https://shotam.info/a?b=1&amp;c=2">ШоТам</a>\n#люди'
    )


def test_note_and_escaping(store, add, cfg):
    n = add(title="А <b> & Б", summary="Опис замінено")
    store.set_note(n, "Моє <слово>")
    text = render_post(store.get(n), cfg.rubric("nature"))
    assert text.startswith("🐾 <b>А &lt;b&gt; &amp; Б</b>\n\nМоє &lt;слово&gt;\n\nЧитати:")
    assert "Опис" not in text and text.endswith("#природа")


def test_too_long(store, add, cfg):
    with pytest.raises(PostTooLong):
        render_post(store.get(add(title="я" * 4090)), cfg.rubric("people"))


def test_no_description(store, add, cfg):
    n = add(summary="")
    with pytest.raises(NoDescription):
        render_post(store.get(n), cfg.rubric("people"))
    store.set_note(n, "Мій текст")
    assert "Мій текст" in render_post(store.get(n), cfg.rubric("people"))


@pytest.mark.parametrize(
    ("summary", "expected"),
    [
        ("Повний опис. Без обриву", "Повний опис. Без обриву"),
        ("Перше речення. Друге обірвано на […]", "Перше речення."),
        ("Перше речення. Подібні відкриття рідкісні п...", "Перше речення."),
        ("Він сказав: «Так!» Далі […] Сообщение Назва появились сначала на Сайт .", "Він сказав: «Так!»"),
        ("У бібліотеці J. N. Petit у місті, […]", "У бібліотеці J. N. Petit у місті…"),
        ("[…]", ""),
        ("", ""),
    ],
)
def test_excerpt(summary, expected):
    assert excerpt(summary) == expected


def test_excerpt_limit():
    assert excerpt("Речення з кількох слів. " * 40).endswith("слів.")
    assert len(excerpt("Речення з кількох слів. " * 40)) <= DESCRIPTION_LIMIT
    long = excerpt("слово " * 200)
    assert long.endswith("слово…") and len(long) <= DESCRIPTION_LIMIT


def test_image_conditions(store, add, cfg):
    n = add(image_url="https://e.com/1.jpg")
    assert post_image(store.get(n), cfg, "текст") is None  # редактор її не бачив
    store.set_image(n, "file")
    news = store.get(n)
    assert post_image(news, cfg, "<b>" + "я" * 1024 + "</b>") == "file"
    assert post_image(news, cfg, "я" * 1025) is None
    store.set_image_off(n, True)
    assert post_image(store.get(n), cfg, "текст") is None
    other = add(source_id="вилучене")
    store.set_image(other, "file")
    assert post_image(store.get(other), cfg, "текст") is None
