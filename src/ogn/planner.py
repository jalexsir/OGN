"""План дня: години виходу, підтвердження, пауза (data-model.md, day_plan)."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from ogn.config import KYIV, Config, minutes
from ogn.store import DayPlan, News, Store

GRACE = timedelta(minutes=5)


def day_grid(cfg: Config, limit: int) -> list[time]:
    """Години дня: базові або рівномірні, якщо новин більше."""
    if limit <= len(cfg.slots):
        return list(cfg.slots)
    first, last = minutes(cfg.slots[0]), minutes(cfg.extended_until)
    step = (last - first) / (limit - 1)
    return [time(*divmod(int(first + step * i), 60)) for i in range(limit)]


def free_times(cfg: Config, day: date, limit: int, now: datetime, taken: list[datetime]) -> list[datetime]:
    """Час, що ще не минув і не зайнятий."""
    gap = timedelta(minutes=cfg.min_gap_minutes) if limit > len(cfg.slots) else timedelta(seconds=1)
    free = []
    for t in day_grid(cfg, limit):
        when = datetime.combine(day, t, KYIV)
        if when > now and all(abs(when - other) >= gap for other in taken):
            free.append(when)
    return free[: max(0, limit - len(taken))]


@dataclass(frozen=True)
class Forecast:
    when: datetime | None
    days: int
    needs_confirmation: bool


class DayPlanner:
    def __init__(self, store: Store, cfg: Config, clock: Callable[[], datetime]) -> None:
        self._store = store
        self._cfg = cfg
        self._clock = clock

    @property
    def base_limit(self) -> int:
        return len(self._cfg.slots)

    def today(self) -> date:
        return self._clock().astimezone(KYIV).date()

    def plan(self, day: date | None = None) -> DayPlan | None:
        return self._store.plan(day or self.today())

    def _free(self, day: date, limit: int) -> list[datetime]:
        return free_times(self._cfg, day, limit, self._clock(), self._store.planned_times(day))

    def suggested_limit(self) -> int:
        """Скільки новин може вийти сьогодні, якщо збільшити кількість."""
        day = self.today()
        used = len(self._store.planned_times(day))
        return max(self.base_limit, min(self._cfg.max_posts, used + len(self._store.queue())))

    def preview(self, limit: int | None = None) -> list[tuple[datetime, News]]:
        """Що і коли вийде сьогодні: уже призначене або запропоноване."""
        plan = self.plan()
        if plan and plan.status == "confirmed":
            queue = [n for n in self._store.queue() if n.planned_at and n.planned_at.astimezone(KYIV).date() == plan.day]
            return sorted(((n.planned_at, n) for n in queue), key=lambda x: x[0])
        return list(zip(self._free(self.today(), limit or self.base_limit), self._store.queue()))

    def propose_if_due(self) -> DayPlan | None:
        """Новий план, якщо вже час, а плану на сьогодні ще немає."""
        now = self._clock().astimezone(KYIV)
        if now.time() < self._cfg.plan_at or self.plan() or not self._free(now.date(), self.base_limit):
            return None
        return self.plan() if self._store.propose(now.date(), self.base_limit) else None

    def confirm(self, day: date, limit: int) -> bool:
        if day != self.today() or not self.base_limit <= limit <= self._cfg.max_posts:
            return False
        times = dict(zip((n.id for n in self._store.queue()), self._free(day, limit)))
        return self._store.confirm(day, limit, times)

    def pause(self, day: date) -> bool:
        return self._store.pause(day, self.base_limit)

    def resume(self, day: date) -> bool:
        return day == self.today() and self._store.resume(day)

    def fill(self) -> None:
        """Віддає вільний час підтвердженого дня новинам, що чекають."""
        plan = self.plan()
        if plan and plan.status == "confirmed":
            waiting = [n.id for n in self._store.queue() if not n.planned_at]
            self._store.assign(plan.day, dict(zip(waiting, self._free(plan.day, plan.post_limit))))

    def forecast(self, news_id: int) -> Forecast:
        """Коли орієнтовно вийде новина з черги."""
        news = self._store.get(news_id)
        if news and news.planned_at:
            return Forecast(news.planned_at, 0, False)
        waiting = [n.id for n in self._store.queue() if not n.planned_at]
        index = waiting.index(news_id)
        plan = self.plan()
        today: list[datetime] = []
        if not plan or plan.status == "proposed":
            today = self._free(self.today(), self.base_limit)
        if index < len(today):
            return Forecast(today[index], 0, True)
        return Forecast(None, 1 + (index - len(today)) // self.base_limit, True)
