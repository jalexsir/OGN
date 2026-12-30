# Тільки хороші новини (ТХН / OGN)

Telegram-канал [t.me/onlygnua](https://t.me/onlygnua): хороші новини українською, без війни й політики.

Цей репозиторій містить концепцію каналу й програму, яка його наповнює. Вона збирає новини, відсіює заборонені теми, показує решту редакторові в приватному чаті та публікує схвалене за розкладом. Без щоденного підтвердження редактора з черги нічого не виходить.

## Запуск

Потрібен [uv](https://docs.astral.sh/uv/); Python 3.13 він завантажить сам.

1. У @BotFather створіть службового бота. Додайте його адміністратором **тестового** каналу лише з правом публікації.
2. Скопіюйте `.env.example` у `.env` і заповніть. Файл не потрапляє в git; токен нікому не надсилайте.
3. Запустіть:

```powershell
uv sync
uv run python -m ogn
```

4. Напишіть службовому боту `/start`.

Одночасно має працювати лише один процес з одним токеном.

## Тестовий режим

Поки канал перевіряється, розклад вимкнено: схвалена новина виходить через 15 хвилин, без плану дня й підтвердження, навіть уночі. «Сьогодні пауза» й «Прибрати» діють. Режим і затримку задає `[test_mode]` у `config/channel.toml`, а чинний стан показує `/status`.

**Перед публічним запуском** укажіть `enabled = false` і перезапустіть програму. Черга збережеться, але без «Публікуємо» нічого не вийде.

## Щоденна робота

- Нові новини приходять із кнопками «Публікувати» й «Відхилити», а перед карткою — картинка зі статті, якщо вона є. «Без картинки» прибирає її з поста.
- Якщо картинки немає, картка називає причину. «🔄 Знайти картинку» або `/pending` пробує ще раз.
- Щоб вимкнути картинки для джерела, додайте йому `images = false` у `config/channel.toml`.
- За розкладом о 08:00 приходить план дня. Натисніть «Публікуємо».
- «Сьогодні пауза» зупиняє канал до кінця дня.
- `/sources` показує всі джерела й дає вимкнути чи ввімкнути будь-яке. Зміна діє з найближчого збору, без перезапуску. Після ввімкнення перший збір бере лише новини за останні дві доби.
- `/start` показує всі команди.

Години, джерела, рубрики й заборонені слова — у `config/channel.toml`. Зміни діють після перезапуску. Виняток — `enabled` джерела: це лише початковий стан, і щойно ви змінили його через `/sources`, діє ваш вибір.

## Джерела новин

Новини для каналу надходять із 10 відкритих RSS-стрічок, без ключів і авторизації. Чинний перелік — у `config/channel.toml`; числа й приклади нижче — стан на 2026-12-28, для ITC.ua і dev.ua — на 2026-12-29.

| # | Джерело | Теми | RSS-стрічка (GET) | Пройшли фільтр / усього | Приклад новини |
|---|---|---|---|---|---|
| 1 | ШоТам | люди, суспільство | https://shotam.info/feed/ | 4 / 6 | [Рекорд України: колекція значків із Франком](https://shotam.info/zbyrav-ponad-21-rik-istoryk-ustanovyv-rekord-ukrainy-z-kolektsiieiu-znachkiv-i-medaley-iz-frankom-foto/) |
| 2 | Рубрика | люди, рішення | https://rubryka.com/feed/ | 2 / 10 | [«Рубрика» знову в Білому списку медіа](https://rubryka.com/2026/12/28/rubryka-znovu-uvijshla-do-bilogo-spysku-najyakisnishyh-ukrayinskyh-onlajn-media/) |
| 3 | Читомо | книжки, культура | https://chytomo.com/feed/ | 4 / 12 | [The Times назвала найкращі книжки 2026 року](https://chytomo.com/the-times-nazvala-najkrashchi-knyzhky-2026-roku/) |
| 4 | Куншт | наука, культура | https://kunsht.com.ua/feed/ | 31 / 50 | [Якими були різдвяні смаколики](https://www.kunsht.com.ua/articles/tradytsiini-ukrainski-rizdviani-stravy) |
| 5 | LB.ua | культура | https://lb.ua/rss/ukr/culture.xml | 20 / 40 | [Хід козою: символ наступного року](https://lb.ua/culture/2026/12/27/790442_hid_kozoyu_scho_mi_znaiemo_pro.html) |
| 6 | Ukraїner | культура, лонгріди | https://www.ukrainer.net/feed/ | 2 / 10 | [Вулиці Косова. Фотопрогулянка](https://www.ukrainer.net/vulytsi-kosova/) |
| 7 | nauka.ua | наука | https://nauka.ua/rss | 18 / 26 | [Кріт виліз на три метри по водостічній трубі](https://nauka.ua/news/krit-viliz-na-tri-metri-vgoru-po-vodostichnij-trubi-dlya-vtechi-vid-lyudej) |
| 8 | Universe Magazine | космос, наука | https://universemagazine.com/feed/ | 10 / 10 | [Найменша у світі ялинка з 56 атомів](https://universemagazine.com/najmenshu-u-sviti-rizdvyanu-yalynku-stvoryly-z-56-atomiv/) |
| 9 | ITC.ua | технології, ігри, кіно | https://itc.ua/ua/feed/ | 34 / 41 | [Новий «Гаррі Поттер» побив рекорди HBO](https://itc.ua/ua/novini/novyj-garri-potter-pobyv-usi-rekordy-hbo-ta-hbo-max/) |
| 10 | dev.ua | IT, ШІ | https://dev.ua/rss | 17 / 30 | [Шкарпетки зі ШІ для людей із деменцією](https://dev.ua/news/shkarpetky-zi-shi-natkhnenni-prababuseiu-1798532512) |

Зі стрічки ITC.ua беруться лише новини самого ITC.ua (`link_host`): вона містить також посилання на speka.ua і highload.tech.

Щоб перевірити стрічку вручну, відкрийте її адресу в браузері або надішліть `GET` у Postman: має прийти `200` і XML, де кожна новина — окремий `<item>`.

## Перевірки

```powershell
uv run pytest                      # усі тести без мережі
uv run pytest tests/quality -s     # якість фільтра
uv run pytest -m live              # один пост у тестовий канал
```

## Сервер

Linux із `systemd`, від 512 МБ пам'яті. Команди виконуються від адміністратора; код уже лежить у `/opt/ogn`, `.env` заповнено.

```bash
useradd --system --home /opt/ogn --shell /usr/sbin/nologin ogn
cd /opt/ogn
UV_PYTHON_INSTALL_DIR=/opt/uv-python uv sync --no-dev --frozen
mkdir -p data && chown ogn:ogn data .env && chmod 700 data && chmod 600 .env
cp deploy/ogn.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now ogn
journalctl -u ogn -f
```

Копія бази щодня приходить у приватний чат. Відновлення описано в [quickstart](specs/001-good-news-channel/quickstart.md).

## Документи

- [Концепція каналу](GOOD_NEWS_CHANEL.md)
- [Тестовий режим, картинки, ITC.ua і dev.ua](specs/002-test-channel-flow/spec.md): [план](specs/002-test-channel-flow/plan.md), [перевірка й оновлення сервера](specs/002-test-channel-flow/quickstart.md)
- [Специфікація](specs/001-good-news-channel/spec.md), [план](specs/001-good-news-channel/plan.md), [завдання](specs/001-good-news-channel/tasks.md)
