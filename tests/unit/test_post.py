import pytest

from ogn.post import PostTooLong, render_post


def test_example(store, add, cfg):
    n = add(title="Понад 11 тисяч людей встановили рекорд", link="https://shotam.info/a?b=1&c=2")
    assert render_post(store.get(n), cfg.rubric("people")) == (
        "💡 <b>Понад 11 тисяч людей встановили рекорд</b>\n\n"
        'Читати: <a href="https://shotam.info/a?b=1&amp;c=2">ШоТам</a>\n#люди'
    )


def test_note_and_escaping(store, add, cfg):
    n = add(title="А <b> & Б", summary="опис не потрапляє")
    store.set_note(n, "Моє <слово>")
    text = render_post(store.get(n), cfg.rubric("nature"))
    assert text.startswith("🐾 <b>А &lt;b&gt; &amp; Б</b>\n\nМоє &lt;слово&gt;\n\nЧитати:")
    assert "опис" not in text and text.endswith("#природа")


def test_too_long(store, add, cfg):
    with pytest.raises(PostTooLong):
        render_post(store.get(add(title="я" * 4090)), cfg.rubric("people"))
