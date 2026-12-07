"""Select queued observations for one non-preemptive GPU replica."""
import asyncio
from dataclasses import dataclass
import time
import uuid


@dataclass
class Pending:
    obs: object
    request_id: str
    buffer_steps: int | None
    enqueued_ns: int
    future: asyncio.Future


class Microbatcher:
    def __init__(self, infer, max_size, wait_ms):
        self.infer = infer
        self.changed = asyncio.Condition()
        self.pending = []
        self.active = None
        self.last = None
        self.serial = 0
        self.revision = 0
        self.instance = uuid.uuid4().hex
        self._configure(max_size, wait_ms, "fifo")

    def _configure(self, max_size, wait_ms, order):
        if type(max_size) is not int or not 1 <= max_size <= 16 or type(wait_ms) is not int or not 0 <= wait_ms <= 1000:
            raise ValueError("expected batch size 1..16 and wait 0..1000 ms")
        if order not in ("fifo", "least-buffer"):
            raise ValueError("order must be fifo or least-buffer")
        self.max_size, self.wait_ms, self.order = max_size, wait_ms, order

    async def configure(self, max_size, wait_ms, order):
        async with self.changed:
            self._configure(max_size, wait_ms, order)
            self.revision += 1
            self.changed.notify_all()
            return self.status()

    @staticmethod
    def describe(row):
        return {"id": row.request_id, "buffer_steps": row.buffer_steps, "enqueued_ns": row.enqueued_ns}

    def status(self):
        return {"instance": self.instance, "revision": self.revision, "size": self.max_size,
                "wait_ms": self.wait_ms, "order": self.order, "active": self.active, "last": self.last,
                "pending": [self.describe(r) for r in self.pending if not r.future.cancelled()]}

    async def submit(self, obs, request_id=None, buffer_steps=None):
        future = asyncio.get_running_loop().create_future()
        async with self.changed:
            await self.changed.wait_for(lambda: len(self.pending) < 64)
            self.pending.append(Pending(obs, request_id or uuid.uuid4().hex, buffer_steps, time.monotonic_ns(), future))
            self.changed.notify_all()
        return await future

    async def _select(self):
        async with self.changed:
            while True:
                self.pending[:] = [r for r in self.pending if not r.future.cancelled()]
                self.changed.notify_all()
                if not self.pending:
                    await self.changed.wait()
                    continue
                remaining = (self.pending[0].enqueued_ns + self.wait_ms * 1000000 - time.monotonic_ns()) / 1e9
                if len(self.pending) >= self.max_size or remaining <= 0:
                    break
                try:
                    await asyncio.wait_for(self.changed.wait(), remaining)
                except asyncio.TimeoutError:
                    pass
            candidates = [self.describe(r) for r in self.pending]
            ready = list(self.pending)
            if self.order == "least-buffer":
                ready.sort(key=lambda r: (r.buffer_steps is None, r.buffer_steps or 0))
            batch = ready[:self.max_size]
            selected = {id(row) for row in batch}
            self.pending[:] = [r for r in self.pending if id(r) not in selected]
            self.serial += 1
            decision = {"instance": self.instance, "revision": self.revision, "batch_id": self.serial,
                        "order": self.order, "max_size": self.max_size, "wait_ms": self.wait_ms,
                        "ready_count": len(ready), "candidates": candidates, "members": [r.request_id for r in batch],
                        "dispatch_ns": time.monotonic_ns()}
            self.active = decision
            self.changed.notify_all()
            return batch, decision

    async def run(self):
        while True:
            batch, decision = await self._select()
            try:
                results = await asyncio.to_thread(self.infer, [r.obs for r in batch])
                if len(results) != len(batch):
                    raise ValueError("policy returned the wrong number of replies")
            except Exception as exc:
                results = [exc] * len(batch)
            finished_ns = time.monotonic_ns()
            size = sum(not isinstance(result, Exception) for result in results)
            self.active = None
            self.last = dict(decision, finished_ns=finished_ns, successful_members=size)
            for row, result in zip(batch, results):
                if row.future.cancelled():
                    continue
                if isinstance(result, Exception):
                    row.future.set_exception(result)
                else:
                    result["server_timing"] = dict(decision, batch_size=size, request_id=row.request_id,
                        enqueue_ns=row.enqueued_ns, finished_ns=finished_ns,
                        queue_ms=(decision["dispatch_ns"] - row.enqueued_ns) / 1e6,
                        infer_ms=(finished_ns - decision["dispatch_ns"]) / 1e6)
                    row.future.set_result(result)
