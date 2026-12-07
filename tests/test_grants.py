from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lab"))
import grants


class GrantsTest(unittest.TestCase):
    def test_wrap_filter_and_retransmissions(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            cap, end = 8, 12
            slots = [bytes(grants.ROW.size)] * cap
            for n in range(1, end + 1):
                slots[(n-1) % cap] = grants.ROW.pack(n, n*100, (2 << 16) | 8, 10+n%2, 0, 0, 0, 1, 0,
                                                    8, 10, 3, 100, 2, int(n==12), 200, 80)
            (d / "grants.bin").write_bytes(grants.HEADER.pack(grants.MAGIC, cap, end) + b"".join(slots))
            meta, rows = grants.read(d, after=0, rnti=10, start_ns=850)
            self.assertFalse(meta["window_truncated"])
            self.assertEqual([r["seq"] for r in rows], [10,12])
            self.assertEqual(grants.summary(rows)["prb_symbols"],160)
            self.assertEqual(grants.summary(rows)["retx_tbs_bytes"],100)
            self.assertTrue(grants.read(d, after=0)[0]["window_truncated"])
            self.assertEqual(grants.read(d, after=12)[1],[])
            with self.assertRaises(ValueError):
                grants.read(d, after=13)
