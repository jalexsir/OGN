"""План дня: години виходу, підтвердження, пауза (data-model.md, day_plan). Тестовий режим: вихід після затримки."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from ogn.config import KYIV, Config, minutes
from ogn.store import DayPlan, News, Store

GRACE = timedelta(minutes=5)
TEST_GAP = timedelta(minutes=1)  # за одну щохвилинну перевірку виходить одна новина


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
    def test_mode(self) -> bool:
        return self._cfg.test_delay_minutes is not None

    def apply_mode(self) -> bool:
        """Викликається під час запуску: після зміни режиму старий час виходу не діє."""
        return self._store.switch_mode("test" if self.test_mode else "schedule", self.today())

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
        if self.test_mode:
            return None
        now = self._clock().astimezone(KYIV)
        if now.time() < self._cfg.plan_at or self.plan() or not self._free(now.date(), self.base_limit):
            return None
        return self.plan() if self._store.propose(now.date(), self.base_limit) else None

    def confirm(self, day: date, limit: int) -> bool:
        if self.test_mode or day != self.today() or not self.base_limit <= limit <= self._cfg.max_posts:
            return False
        times = dict(zip((n.id for n in self._store.queue()), self._free(day, limit)))
        return self._store.confirm(day, limit, times)

    def pause(self, day: date) -> bool:
        return self._store.pause(day, self.base_limit, whole_queue=self.test_mode)

    def resume(self, day: date) -> bool:
        if day != self.today() or not self._store.resume(day):
            return False
        if self.test_mode:
            self.fill()
        return True

    def fill(self) -> None:
        """Віддає вільний час підтвердженого дня новинам, що чекають."""
        if self.test_mode:
            self._fill_after_delay()
            return
        plan = self.plan()
        if plan and plan.status == "confirmed":
            waiting = [n.id for n in self._store.queue() if not n.planned_at]
            self._store.assign(plan.day, dict(zip(waiting, self._free(plan.day, plan.post_limit))))

    def _fill_after_delay(self) -> None:
        waiting = [n.id for n in self._store.queue() if not n.planned_at]
        if not waiting:
            return
        when = self._clock() + timedelta(minutes=self._cfg.test_delay_minutes)
        taken = self._store.times_after(when - TEST_GAP)
        times = {}
        for news_id in waiting:
            while any(abs(when - other) < TEST_GAP for other in taken):
                when += TEST_GAP
            times[news_id] = when
            taken.append(when)
        self._store.assign(self.today(), times, need_plan=False)

    def forecast(self, news_id: int) -> Forecast:
        """Коли орієнтовно вийде новина з черги; у тестовому режимі без часу — після паузи."""
        news = self._store.get(news_id)
        if self.test_mode or (news and news.planned_at):
            return Forecast(news.planned_at if news else None, 0, False)
        waiting = [n.id for n in self._store.queue() if not n.planned_at]
        index = waiting.index(news_id)
        plan = self.plan()
        today: list[datetime] = []
        if not plan or plan.status == "proposed":
            today = self._free(self.today(), self.base_limit)
        if index < len(today):
            return Forecast(today[index], 0, True)
        return Forecast(None, 1 + (index - len(today)) // self.base_limit, True)
