from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from asgiref.sync import sync_to_async
from django.db import close_old_connections, transaction
from django.db.models import F, Q, Sum
from django.db.models.functions import Coalesce

from django_ai_gateway.models import DailyUsage, Usage

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime

log = logging.getLogger("gateway")


def write_usage(rows: list[Usage]) -> None:
    close_old_connections()
    with transaction.atomic():
        Usage.objects.bulk_create(rows)
        DailyUsage.objects.add_calls(rows)


async def awrite_usage(rows: list[Usage]) -> None:
    await sync_to_async(write_usage)(rows)


class UsageWriter:
    def __init__(
        self,
        write_batch: Callable[[list[Usage]], Awaitable[None]] = awrite_usage,
        max_queue: int = 10_000,
        batch_size: int = 500,
        interval: float = 1.0,
    ) -> None:
        self._write_batch = write_batch
        self._queue: asyncio.Queue[Usage] = asyncio.Queue(max_queue)
        self._batch_size = batch_size
        self._interval = interval
        self._task: asyncio.Task[None] | None = None
        self._dropped_logged_at = 0.0
        self.dropped = 0

    def record(self, usage: Usage) -> None:
        try:
            self._queue.put_nowait(usage)
        except asyncio.QueueFull:
            self.dropped += 1
            if time.monotonic() - self._dropped_logged_at >= 1:
                self._dropped_logged_at = time.monotonic()
                log.warning("usage queue full, %d rows dropped so far", self.dropped)

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        await self.aflush()

    async def aflush(self) -> None:
        while batch := self._drain():
            await self._write(batch)

    async def _run(self) -> None:
        while True:
            if batch := self._drain():
                await self._write(batch)
            if self._queue.qsize() < self._batch_size:
                await asyncio.sleep(self._interval)

    def _drain(self) -> list[Usage]:
        batch = []
        while len(batch) < self._batch_size and not self._queue.empty():
            batch.append(self._queue.get_nowait())
        return batch

    async def _write(self, batch: list[Usage]) -> None:
        try:
            await self._write_batch(batch)
        except Exception:
            log.exception("usage write failed, %d rows lost", len(batch))


def load_token_totals(today: datetime, month_start: datetime) -> dict[int, tuple[int, int]]:
    tokens = F("input_tokens") + F("output_tokens")
    rows = (
        DailyUsage.objects.filter(day__gte=month_start.date())
        .values("project_id")
        .annotate(
            month=Sum(tokens),
            day=Coalesce(Sum(tokens, filter=Q(day=today.date())), 0),
        )
    )
    return {row["project_id"]: (row["day"], row["month"]) for row in rows}
