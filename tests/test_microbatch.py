import asyncio
from contextlib import suppress
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "edge"))
from microbatch import Microbatcher


class BatchTest(unittest.IsolatedAsyncioTestCase):
    async def test_fifo_timeout_and_error_isolation(self):
        calls = []

        def infer(rows):
            calls.append(rows)
            return [ValueError("bad observation") if row < 0 else {"value": row} for row in rows]

        batch = Microbatcher(infer, 2, 12)
        worker = asyncio.create_task(batch.run())
        try:
            a, b = await asyncio.gather(batch.submit(4), batch.submit(7))
            self.assertEqual(calls, [[4, 7]])
            self.assertEqual((a["value"], b["value"]), (4, 7))
            self.assertEqual(a["server_timing"]["batch_id"], b["server_timing"]["batch_id"])
            self.assertEqual(a["server_timing"]["batch_size"], 2)
            lone = await asyncio.wait_for(batch.submit(3), 1)
            self.assertEqual(lone["server_timing"]["batch_size"], 1)
            bad, good = await asyncio.gather(batch.submit(-1), batch.submit(8), return_exceptions=True)
            self.assertIsInstance(bad, ValueError)
            self.assertEqual(good["value"], 8)
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker

    async def test_live_change_reorders_only_waiting_requests(self):
        calls = []

        def infer(rows):
            calls.append(rows)
            return [{"value": x} for x in rows]

        scheduler = Microbatcher(infer, 3, 1000)
        worker = asyncio.create_task(scheduler.run())
        try:
            a = asyncio.create_task(scheduler.submit(1, "first", 4))
            b = asyncio.create_task(scheduler.submit(2, "urgent", 0))
            async with scheduler.changed:
                await asyncio.wait_for(scheduler.changed.wait_for(lambda: len(scheduler.pending) == 2), 1)
            before = scheduler.status()
            await scheduler.configure(1, 0, "least-buffer")
            replies = await asyncio.gather(a, b)
            self.assertEqual(calls, [[2], [1]])
            receipt = replies[1]["server_timing"]
            self.assertEqual((receipt["revision"], receipt["ready_count"], receipt["instance"]),
                             (before["revision"] + 1, 2, before["instance"]))
            self.assertEqual([c["id"] for c in receipt["candidates"]], ["first", "urgent"])
            with self.assertRaises(ValueError):
                await scheduler.configure(0, 0, "fifo")
            self.assertEqual(scheduler.status()["revision"], receipt["revision"])
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
