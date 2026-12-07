import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lab"))
from requests_trace import one_way, write_requests


class RequestsTest(unittest.TestCase):
    def test_offset_bounds_contain_asymmetric_delays(self):
        # Monotonic clocks differ by 100 ms. Calibration and data paths are asymmetric.
        ms = 1000000
        p = {"tx_ns": 0, "receive_ns": 102*ms, "reply_ns": 103*ms, "rx_ns": 5*ms}
        bounds = one_way({"tx_ns": 80*ms, "rx_ns": 119*ms},
                         {"receive_ns": 210*ms, "reply_ns": 215*ms}, [p])
        for key, truth in (("up_ms", 30), ("down_ms", 4)):
            self.assertLessEqual(bounds[key][0], truth)
            self.assertGreaterEqual(bounds[key][1], truth)
        self.assertEqual(one_way({"tx_ns": 0,"rx_ns": 4}, {"receive_ns": 1,"reply_ns": 2}, [p])["status"],
                         "inconsistent_clocks")
        self.assertIsNone(one_way({}, {}, []))

    def test_adopted_unused_and_legacy_measurements(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            trace = [{"event":"infer","number":i,"control_request":i,"request_id":str(i),"observed_ns":1}
                     for i in (1,2)]
            trace.append({"event":"infer_error","number":3,"control_request":3})
            (p/"trace.jsonl").write_text("".join(json.dumps(e)+"\n" for e in trace))
            (p/"control.jsonl").write_text(json.dumps({"tick":7,"start_ns":2000001,"executed_request":1,"action_index":2})+"\n")
            rows = write_requests(p)
            self.assertEqual([r["status"] for r in rows], ["adopted","returned_unused","rpc_error"])
            self.assertEqual((rows[0]["first_action_index"],rows[0]["age_at_first_action_ms"]),(2,2))
            self.assertIsNone(rows[0]["ul_grants_in_rpc_window"])
            (p/"control.jsonl").unlink()
            self.assertEqual(write_requests(p)[0]["status"], "adoption_unobserved")
