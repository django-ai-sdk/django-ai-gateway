from __future__ import annotations

import math
import time
from collections import Counter, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from django_ai_gateway.metering import TokenUsage
    from django_ai_gateway.snapshot import ProjectView


class LimitExceededError(Exception):
    def __init__(self, limit: str, retry_after: int) -> None:
        super().__init__(f"{limit} reached")
        self.limit = limit
        self.retry_after = max(1, retry_after)


@dataclass(slots=True)
class LimitSlot:
    tracker: LimitTracker
    project_id: int
    released: bool = False

    def release(self, usage: TokenUsage | None) -> None:
        if not self.released:
            self.released = True
            tokens = (usage.input_tokens or 0) + (usage.output_tokens or 0) if usage else 0
            self.tracker.release(self.project_id, tokens)


class LimitTracker:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._open_streams: Counter[int] = Counter()
        self._request_times: dict[int, deque[float]] = {}
        self._tokens_by_day: dict[tuple[int, str], int] = {}
        self._tokens_by_month: dict[tuple[int, str], int] = {}
        self._period_keys_second = -1
        self._period_keys = ("", "")

    def seed(self, project_id: int, tokens_today: int, tokens_this_month: int) -> None:
        now = self._now()
        self._tokens_by_day[project_id, f"{now:%Y-%m-%d}"] = tokens_today
        self._tokens_by_month[project_id, f"{now:%Y-%m}"] = tokens_this_month

    def acquire(self, project: ProjectView) -> LimitSlot:
        now = self._now()
        timestamp = now.timestamp()
        if (
            project.max_open_streams is not None
            and self._open_streams[project.id] >= project.max_open_streams
        ):
            raise LimitExceededError("max_open_streams", 1)
        times = None
        if project.max_requests_per_minute is not None:
            times = self._request_times.setdefault(project.id, deque())
            while times and times[0] <= timestamp - 60:
                times.popleft()
            if len(times) >= project.max_requests_per_minute:
                raise LimitExceededError(
                    "max_requests_per_minute", math.ceil(times[0] + 60 - timestamp)
                )
        day_key, month_key = self._get_period_keys(now)
        day_used = self._tokens_by_day.get((project.id, day_key), 0)
        if project.max_tokens_per_day is not None and day_used >= project.max_tokens_per_day:
            tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            raise LimitExceededError(
                "max_tokens_per_day", math.ceil((tomorrow - now).total_seconds())
            )
        month_used = self._tokens_by_month.get((project.id, month_key), 0)
        if project.max_tokens_per_month is not None and month_used >= project.max_tokens_per_month:
            first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            next_month = (first + timedelta(days=32)).replace(day=1)
            raise LimitExceededError(
                "max_tokens_per_month", math.ceil((next_month - now).total_seconds())
            )
        if times is not None:
            times.append(timestamp)
        self._open_streams[project.id] += 1
        return LimitSlot(self, project.id)

    def release(self, project_id: int, tokens: int) -> None:
        self._open_streams[project_id] -= 1
        if tokens:
            day_key, month_key = self._get_period_keys(self._now())
            day, month = (project_id, day_key), (project_id, month_key)
            self._tokens_by_day[day] = self._tokens_by_day.get(day, 0) + tokens
            self._tokens_by_month[month] = self._tokens_by_month.get(month, 0) + tokens

    def _get_period_keys(self, now: datetime) -> tuple[str, str]:
        second = int(now.timestamp())
        if second != self._period_keys_second:
            self._period_keys_second = second
            self._period_keys = (f"{now:%Y-%m-%d}", f"{now:%Y-%m}")
        return self._period_keys

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), UTC)
