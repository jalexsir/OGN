import copy

import pytest

from ogn.config import ConfigError, parse_config, parse_secrets, read_env

TOKEN = "123456:" + "a" * 35


def test_channel_file_is_valid(raw_config):
    cfg = parse_config(raw_config)
    assert [f"{t:%H:%M}" for t in cfg.slots] == ["09:00", "13:00", "17:00", "21:00"]
    assert len(cfg.sources) == 10 and all(s.enabled for s in cfg.sources)
    assert {r.key for r in cfg.rubrics} == {"science", "sport", "culture", "people", "nature"}


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("schedule", "slots", []),
        ("schedule", "slots", ["09:00", "09:00"]),
        ("schedule", "slots", ["08:59"]),
        ("schedule", "slots", ["22:00"]),
        ("schedule", "slots", ["25:00"]),
        ("schedule", "plan_at", "09:00"),
        ("schedule", "max_posts", 3),
        ("schedule", "max_posts", 9),
        ("schedule", "min_gap_minutes", 120),
        ("schedule", "extended_until", "22:00"),
        ("collection", "interval_minutes", 4),
        ("collection", "interval_minutes", 61),
        ("collection", "max_candidates", 11),
        ("collection", "max_candidates", True),
    ],
)
def test_bad_settings_name_the_field(raw_config, section, key, value):
    raw_config[section][key] = value
    with pytest.raises(ConfigError, match=f"{section}.{key}" if key != "min_gap_minutes" else "max_posts"):
        parse_config(raw_config)


@pytest.mark.parametrize(
    ("table", "key", "value"),
    [
        ("sources", "id", ""),
        ("sources", "id", "a" * 41),
        ("sources", "id", "ITC"),
        ("sources", "id", "шотам"),
        ("sources", "id", "a:1"),
        ("sources", "url", "ftp://example.com"),
        ("sources", "default_rubric", "немає"),
        ("sources", "max_per_run", 0),
        ("sources", "link_host", "https://itc.ua"),
        ("sources", "link_host", "itc.ua/ua"),
        ("sources", "link_host", ""),
        ("sources", "link_host", 5),
        ("rubrics", "hashtag", "дві частини"),
        ("rubrics", "key", "Ключ"),
        ("rules", "patterns", ["сло*во"]),
        ("rules", "patterns", ["*"]),
        ("rules", "reason", ""),
    ],
)
def test_bad_tables(raw_config, table, key, value):
    raw_config[table][0][key] = value
    with pytest.raises(ConfigError, match=rf"{table}\[0\]\.{key}"):
        parse_config(raw_config)


@pytest.mark.parametrize("table", ["sources", "rubrics", "rules"])
def test_duplicates_and_empty_tables(raw_config, table):
    doubled = copy.deepcopy(raw_config)
    doubled[table].append(copy.deepcopy(doubled[table][0]))
    with pytest.raises(ConfigError, match=table):
        parse_config(doubled)
    raw_config[table] = []
    with pytest.raises(ConfigError):
        parse_config(raw_config)


def test_needs_an_active_source(raw_config):
    for s in raw_config["sources"]:
        s["enabled"] = False
    with pytest.raises(ConfigError, match="sources"):
        parse_config(raw_config)


def test_secrets(tmp_path, monkeypatch):
    for name in ("BOT_TOKEN", "EDITOR_ID", "CHANNEL_ID", "DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / ".env"
    path.write_text(f"# коментар\nBOT_TOKEN={TOKEN}\nEDITOR_ID=42\nCHANNEL_ID=-100123\nDB_PATH=\n", encoding="utf-8")
    secrets = parse_secrets(read_env(path))
    assert (secrets.editor_id, secrets.channel_id) == (42, -100123)
    assert secrets.db_path.as_posix() == "data/ogn.db"
    assert TOKEN not in repr(secrets)


def test_secret_value_is_not_in_error():
    with pytest.raises(ConfigError) as e:
        parse_secrets({"BOT_TOKEN": "таємниця", "EDITOR_ID": "1", "CHANNEL_ID": "@onlygnua"})
    assert "таємниця" not in str(e.value)
    with pytest.raises(ConfigError, match="EDITOR_ID"):
        parse_secrets({"BOT_TOKEN": TOKEN, "EDITOR_ID": "я", "CHANNEL_ID": "@onlygnua"})


def test_images_are_on_unless_switched_off(raw_config):
    first, second = raw_config["sources"][:2]
    first["images"] = False
    cfg = parse_config(raw_config)
    assert not cfg.images_allowed(first["id"]) and cfg.images_allowed(second["id"])
    assert not cfg.images_allowed("вилучене")
    first["images"] = "так"
    with pytest.raises(ConfigError, match=r"sources\[0\]\.images"):
        parse_config(raw_config)


@pytest.mark.parametrize(
    ("section", "delay"),
    [(None, None), ({"enabled": False, "delay_minutes": 15}, None), ({"enabled": True}, 15),
     ({"enabled": True, "delay_minutes": 1}, 1), ({"enabled": True, "delay_minutes": 120}, 120)],
)
def test_test_mode(raw_config, section, delay):
    raw_config.pop("test_mode", None)
    if section is not None:
        raw_config["test_mode"] = section
    assert parse_config(raw_config).test_delay_minutes == delay


@pytest.mark.parametrize(
    ("section", "field"),
    [
        ({}, "enabled"),
        ({"enabled": "так"}, "enabled"),
        ({"enabled": True, "delay_minutes": 0}, "delay_minutes"),
        ({"enabled": True, "delay_minutes": 121}, "delay_minutes"),
        ({"enabled": False, "delay_minutes": "15"}, "delay_minutes"),
        ({"enabled": True, "delay_minutes": True}, "delay_minutes"),
    ],
)
def test_bad_test_mode(raw_config, section, field):
    raw_config["test_mode"] = section
    with pytest.raises(ConfigError, match=rf"test_mode\.{field}"):
        parse_config(raw_config)


def test_longest_source_id(raw_config):
    raw_config["sources"][0]["id"] = "a" * 40
    assert parse_config(raw_config).sources[0].id == "a" * 40
