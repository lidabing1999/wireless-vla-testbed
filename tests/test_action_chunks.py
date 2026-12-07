from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sim"))
from action_chunks import ActionChunks, lead_steps


class Action(int):
    def tolist(self):
        return [int(self)]


class Clock:
    request = 0
    finished = 0
    pending = None
    response = None

    def submit(self, client, obs, timestamp, buffer_steps):
        assert self.pending is None
        self.pending = object()
        self.request += 1

    def receive(self):
        if self.response is not None:
            chunk = list(map(Action, self.response))
            self.response = self.pending = None
            return chunk

    def hold(self):
        return [-1]


class ActionUpdateTest(unittest.TestCase):
    def test_overlap_and_late_lone_request(self):
        controller = ActionChunks(4, 2)
        clock = Clock()
        tick = lambda: controller.next(clock, None, lambda: {})
        self.assertEqual(tick()[1], "hold")
        clock.response = range(10)
        self.assertEqual(tick()[0], [0])
        self.assertEqual(tick()[0], [1])
        for expected in (2, 3):
            value, _, trace = tick()
            self.assertEqual((value, trace["pending_request"], trace["executed_request"]), ([expected], 2, 1))
        self.assertEqual(tick()[1], "hold")
        self.assertEqual(clock.request, 2)
        clock.response = range(10, 20)
        value, _, trace = tick()
        self.assertEqual((value, trace["skipped_prefix"], trace["executed_request"]), ([12], 2, 2))

    def test_early_adoption_and_chunk_baseline(self):
        for lead in (0, 2):
            c = ActionChunks(3, lead)
            clock = Clock()
            tick = lambda: c.next(clock, None, dict)
            tick()
            clock.response = [0, 1, 2, 3, 4]
            self.assertEqual(tick()[0], [0])
            if lead:
                self.assertEqual(tick()[0], [1])
                clock.response = range(10, 15)
                value, _, trace = tick()
                self.assertEqual((value, trace["replaced_actions"], trace["skipped_prefix"]), ([11], 1, 1))
            else:
                self.assertEqual([tick()[0], tick()[0]], [[1], [2]])
                self.assertEqual(clock.request, 1)
                self.assertEqual(tick()[1], "hold")
                self.assertEqual(clock.request, 2)

    def test_expired_chunk_can_request_again(self):
        c, clock = ActionChunks(2, 2), Clock()
        tick = lambda: c.next(clock, None, dict)
        tick()
        clock.response = [1, 2]
        tick()
        # The second request starts with one old action left.
        tick()
        clock.response = [4, 5]
        self.assertEqual(tick()[0], [5])
        self.assertEqual(tick()[1], "hold")
        self.assertEqual(clock.request, 3)
        self.assertEqual(lead_steps("prefetch", 1, None, "realtime"), 1)
        for settings in [("prefetch", 5, 6, "realtime"), ("prefetch", 5, 2, "blocking"), ("chunk", 4, 1, "realtime")]:
            with self.assertRaises(ValueError):
                lead_steps(*settings)
