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

## Щоденна робота

- Нові новини приходять із кнопками «Публікувати» й «Відхилити».
- О 08:00 приходить план дня. Натисніть «Публікуємо».
- «Сьогодні пауза» зупиняє канал до кінця дня.
- `/start` показує всі команди.

Години, джерела, рубрики й заборонені слова — у `config/channel.toml`. Зміни діють після перезапуску.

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
- [Специфікація](specs/001-good-news-channel/spec.md), [план](specs/001-good-news-channel/plan.md), [завдання](specs/001-good-news-channel/tasks.md)
