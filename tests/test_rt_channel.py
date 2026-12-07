import hashlib
import json
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lab"))
from rt_channel import BUNDLE, replay_config, validate_channel


class RayTracedChannelTest(unittest.TestCase):
    def test_crossing_matches_handshake_and_scales_every_iq_coefficient(self):
        settings = validate_channel({"preset": "factory-crossing", "loss_db": 6, "snapshot_ms": 25}, "siso20")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            yaml, handshake = replay_config(settings, 3_351_360_000, root)
            entry, = json.loads((root / "channel.yaml").read_text())["entries"]
            receipt = json.loads((root / "channel.json").read_text())
            data = (root / "channel.cf32").read_bytes()
            self.assertIn("cirdb: 1", yaml)
            self.assertIn(str(root / "channel.cf32"), yaml)
            self.assertEqual(handshake["model_id"], 5)
            self.assertEqual(handshake["model_id"], entry["model_id"])
            self.assertEqual((entry["n_tx"], entry["n_rx"], entry["L"], entry["S"]), (1, 1, 8, 160))
            self.assertEqual(entry["snapshot_dt_s"], 0.025)
            self.assertEqual(entry["nbytes"], len(data))
            self.assertEqual(hashlib.sha256(data).hexdigest(), receipt["replay_sha256"])
            original = (BUNDLE / "factory-crossing.cf32").read_bytes()
            self.assertEqual(len(original), len(data))
            for (value,), (reference,) in zip(struct.iter_unpack("<f", data), struct.iter_unpack("<f", original)):
                self.assertTrue(math.isclose(value, reference * 10 ** (-6 / 20), rel_tol=1e-6))

    def test_transparent_legacy_carriers_and_incompatible_factory_settings(self):
        off = validate_channel({"preset": "off"}, "mimo40")
        with tempfile.TemporaryDirectory() as temp:
            yaml, _ = replay_config(off, 3_319_680_000, Path(temp))
            self.assertEqual(yaml, "  cirdb: 0")
            self.assertEqual(list(Path(temp).iterdir()), [])
        for raw, carrier in [({"preset": "factory-clear"}, "siso100"),
                             ({"preset": "factory-clear", "snapshot_ms": 20}, "siso20"),
                             ({"preset": "factory-crossing", "snapshot_ms": 0}, "siso20"),
                             ({"preset": "factory-clear", "loss_db": float("nan")}, "siso20")]:
            with self.subTest(raw=raw, carrier=carrier), self.assertRaises(ValueError):
                validate_channel(raw, carrier)

    def test_inf_uses_its_own_manifest_and_both_ends_select_the_replay(self):
        settings = validate_channel({"preset": "inf-sh"}, "siso20")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _, handshake = replay_config(settings, 3_351_360_000, root)
            receipt = json.loads((root / "channel.json").read_text())
            entry, = json.loads((root / "channel.yaml").read_text())["entries"]
            self.assertIn("InF-SH", receipt["source_model"])
            self.assertEqual((entry["S"], entry["L"], entry["snapshot_dt_s"]), (160, 8, 0.05))
            self.assertEqual(entry["model_id"], handshake["model_id"])
            bundle = BUNDLE.parent / "tr38901/inf-sh.cf32"
            self.assertEqual((root / "channel.cf32").read_bytes(), bundle.read_bytes())
            self.assertNotEqual(bundle.read_bytes(), (BUNDLE / "factory-crossing.cf32").read_bytes())
