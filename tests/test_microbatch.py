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
