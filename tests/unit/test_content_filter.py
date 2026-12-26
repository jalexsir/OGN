import pytest

from ogn.config import Rule
from ogn.content_filter import NOT_UKRAINIAN, ContentFilter, is_ukrainian


@pytest.fixture
def channel(cfg):
    return ContentFilter(cfg.rules)


def one(pattern):
    return ContentFilter([Rule("Р", (), (pattern,))])


@pytest.mark.parametrize(
    ("pattern", "text", "hit"),
    [
        ("рф", "удар рф сьогодні", True),
        ("рф", "морфій", False),
        ("росі*", "у росії", True),
        ("росі*", "просіяти борошно", False),
        ("*воєн*", "післявоєнний", True),
        ("полегл*", "наполегливість", False),
        ("зсув* ґрунту", "через зсуви  ґрунту", True),
        ("зсув* ґрунту", "зсув графіка", False),
        ("перемир'*", "різдвяне перемир’я", True),
    ],
)
def test_patterns(pattern, text, hit):
    assert bool(one(pattern).black_terms(text)) is hit


@pytest.mark.parametrize(
    ("title", "reason"),
    [
        ("Бійці прикрасили ялинку", "Війна"),
        ("Дітей навчили колядувати в укритті", "Війна"),
        ("Ветеран відкрив пекарню", "Ветерани"),
        ("Відбудова школи завершена, діти раді", "Відновлення"),
        ("Волонтери посадили ліс", "Волонтерство й донорство"),
        ("Донорів крові привітали піснею", "Волонтерство й донорство"),
        ("Місто збудувало громадський вітряк", "Енергетика"),
        ("Росіяни знову програли в шахи", "Росія"),
        ("Президент привітав країну", "Політика"),
        ("Поліція розкрила крадіжку картини", "Злочини"),
        ("Унаслідок ДТП ніхто не загинув", "Війна"),
        ("Пожежу швидко згасили", "Аварії, катастрофи, смерть"),
        ("Знижки на книжки до кінця тижня", "Реклама"),
    ],
)
def test_every_black_group(channel, title, reason):
    assert channel.reject_reason(title, "", []).startswith(reason)


def test_category_alone_rejects(channel):
    assert channel.reject_reason("Затишна історія однієї родини", "", ["Військо"]).startswith("Війна: категорія")
    assert channel.reject_reason("Затишна історія однієї родини", "", ["PROMOTED"]).startswith("Реклама")


@pytest.mark.parametrize(
    "title",
    [
        "У Мумбаї відкрили «Українську книжкову поличку»",
        "Уперше в Європі бджолам хочуть надати юридичні права",
        "33 400 колосків і 668 снопів: створили п’ятиметровий дідух",
        "Українка виграла золото чемпіонату Європи з плавання",
        "Фізики створили різдвяну ялинку з однієї молекули",
        "Завдяки наполегливості школярка виростила рідкісну орхідею",
    ],
)
def test_good_news_passes(channel, title):
    assert channel.reject_reason(title, "", ["Новини"]) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Добра новина про їжаків", True),
        ("Хорошая новость про ежей и мышей", False),
        ("Новости города сегодня читать онлайн", False),
        ("Good news from around the world", False),
        ("NASA показала фото Місяця", True),
        ("2027", False),
    ],
)
def test_language(channel, text, expected):
    assert is_ukrainian(text) is expected
    if not expected:
        assert channel.reject_reason(text, "", []) == NOT_UKRAINIAN


def test_black_terms_are_ordered_and_unique(channel):
    assert channel.black_terms("Пам'ять полеглих. Вшанували полеглих і військових.") == ("полеглих", "військових")
