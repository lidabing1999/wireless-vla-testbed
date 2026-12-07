"""One FIFO for all policy connections sharing a model replica."""
import asyncio
import time


class Microbatcher:
    def __init__(self, infer, max_size, wait_ms):
        if not 1 <= max_size <= 16 or not 0 <= wait_ms <= 1000:
            raise ValueError("expected batch size 1..16 and wait 0..1000 ms")
        self.infer = infer
        self.max_size = max_size
        self.wait = wait_ms / 1000
        self.queue = asyncio.Queue(maxsize=64)
        self.serial = 0

    async def submit(self, obs):
        future = asyncio.get_running_loop().create_future()
        await self.queue.put((time.monotonic(), obs, future))
        return await future

    async def run(self):
        while True:
            first = await self.queue.get()
            batch = [first]
            deadline = first[0] + self.wait
            while len(batch) < self.max_size:
                try:
                    item = self.queue.get_nowait()
                except asyncio.QueueEmpty:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    try:
                        item = await asyncio.wait_for(self.queue.get(), left)
                    except asyncio.TimeoutError:
                        break
                batch.append(item)
            batch = [row for row in batch if not row[2].cancelled()]
            if not batch:
                continue
            started = time.monotonic()
            self.serial += 1
            try:
                results = await asyncio.to_thread(self.infer, [row[1] for row in batch])
                if len(results) != len(batch):
                    raise ValueError("policy returned the wrong number of replies")
            except Exception as exc:
                results = [exc] * len(batch)
            infer_ms = (time.monotonic() - started) * 1000
            size = sum(not isinstance(row, Exception) for row in results)
            for (arrival, _, future), result in zip(batch, results):
                if future.cancelled():
                    continue
                if isinstance(result, Exception):
                    future.set_exception(result)
                else:
                    result["server_timing"] = {"batch_id": self.serial, "batch_size": size,
                                               "queue_ms": (started - arrival) * 1000, "infer_ms": infer_ms}
                    future.set_result(result)
