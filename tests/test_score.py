import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lab"))
from score import score


class ScoreTest(unittest.TestCase):
    def test_shared_work_is_counted_once_and_missing_arms_are_visible(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            roster = []
            for ue in (1, 2):
                d = root / str(ue)
                d.mkdir()
                roster.append({"ue": ue, "run_dir": str(ue)})
                (d/"condition.json").write_text(json.dumps({"ue": ue, "init_state": 0}))
                (d/"task1.json").write_text(json.dumps({"success": True, "error": None}))
                (d/"control.jsonl").write_text(json.dumps({"action":"policy","start_ns":100,"end_ns":1000000100}))
                (d/"requests.jsonl").write_text(json.dumps({"status":"adopted","age_at_first_action_ms":ue*100,
                    "edge":{"instance":"edge","batch_id":4,"dispatch_ns":0,"finished_ns":20000000,
                            "members":["a","b"],"ready_count":3,"revision":2}}))
                (d/"grant-window.json").write_text(json.dumps({"status":"complete","session":"s"}))
                (d/"grants.csv").write_text("seq,mono_ns,rnti,prbs,symbols,harq_round\n1,500,33,8,11,0\n")
            (root/"summary.json").write_text(json.dumps({"arms":roster+[{"ue":3}]}))
            r = score([root], 150, .8)
            self.assertEqual(r["task_results"], {"succeeded":2,"observed":2,"expected":3})
            self.assertEqual(r["observed_gpu"]["service_ms"], 20)
            self.assertEqual(r["observed_gpu"]["decisions_with_choice"], 1)
            self.assertEqual(r["observed_ul"]["prb_symbols"], 88)
            self.assertEqual([a["useful_within_budget"]["on_time"] for a in r["arms"]], [1,0])
            self.assertEqual([a["task_on_time"] for a in r["arms"]], [False,False])
            with self.assertRaises(ValueError):
                score([root,root/"1"])
