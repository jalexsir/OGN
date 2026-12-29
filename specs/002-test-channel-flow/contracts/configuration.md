# Contract: конфігурація, зміни до 001

Доповнює [configuration.md](../../001-good-news-channel/contracts/configuration.md).

```toml
[test_mode]
enabled = true       # false або без розділу: діє розклад
delay_minutes = 15

[[sources]]
id = "itc"
name = "ITC.ua"
url = "https://itc.ua/ua/feed/"
enabled = true
max_per_run = 1
default_rubric = "science"
link_host = "itc.ua"     # необов'язкове

[[sources]]
id = "devua"
name = "dev.ua"
url = "https://dev.ua/rss"
enabled = true
max_per_run = 1
default_rubric = "science"
```

## Перевірки

- `test_mode` необов'язковий. Якщо розділ є, `enabled` обов'язкове, булеве.
- `delay_minutes`: ціле від 1 до 120, типово 15.
- `[schedule]` лишається обов'язковим і перевіряється також у тестовому режимі.
- `link_host`: домен без схеми, порту й шляху. Збігається сам домен, `www.` і піддомени; `notitc.ua` не збігається з `itc.ua`.
- Зміни діють після перезапуску.
