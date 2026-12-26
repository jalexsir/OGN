"""Якість фільтра на рішеннях редактора (SC-005): uv run pytest tests/quality -s"""

import json
from pathlib import Path

import pytest

from ogn.content_filter import ContentFilter

DATA = Path(__file__).parent.parent / "data/control_set.jsonl"


def test_filter_quality(cfg):
    items = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines()]
    flt = ContentFilter(cfg.rules)
    reasons = {x["n"]: flt.reject_reason(x["title"], x["summary"], x["categories"]) for x in items}
    black = [x for x in items if x["verdict"] == "black"]
    good = [x for x in items if x["verdict"] == "good"]
    missed = [x for x in black if not reasons[x["n"]]]
    lost = [x for x in good if reasons[x["n"]]]
    caught, passed = 1 - len(missed) / len(black), 1 - len(lost) / len(good)

    print(f"\nВідсіяно чорного: {caught:.0%} із {len(black)}. Пропущено доброго: {passed:.0%} із {len(good)}.")
    for x in missed:
        print(f"  ПРОПУСТИВ чорне {x['n']}: {x['title']}")
    for x in lost:
        print(f"  ВІДСІЯВ добре {x['n']}: {x['title']} ({reasons[x['n']]})")

    assert len(items) >= 100
    if not all(x["confirmed"] for x in items):
        pytest.skip("Рішення ще не підтвердив редактор (T023): показники попередні")
    assert caught >= 0.95
    assert passed >= 0.70
