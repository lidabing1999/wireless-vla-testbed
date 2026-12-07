import ctypes
from pathlib import Path
import subprocess
import tempfile
import unittest


class PrbTest(unittest.TestCase):
    def test_cell_override_clear_and_floor(self):
        source = Path(__file__).resolve().parents[1] / "ran/prb/dapp.c"
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "dapp.so"
            subprocess.run(["cc", "-std=c11", "-shared", "-fPIC", str(source), "-o", lib], check=True)
            dapp = ctypes.CDLL(str(lib))
            dapp.wvla_prb_policy.restype = ctypes.c_uint64
            dapp.wvla_prb_limit.argtypes = [ctypes.c_uint64, ctypes.c_int, ctypes.c_int]

            def limit(ue, available=51):
                return dapp.wvla_prb_limit(dapp.wvla_prb_policy(ue), 5, available)

            self.assertEqual(limit(7), 51)
            dapp.wvla_prb_set(0, 8)
            dapp.wvla_prb_set(7, 24)
            self.assertEqual((limit(7), limit(8), limit(7, 13)), (24, 8, 13))
            dapp.wvla_prb_set(7, 0)
            self.assertEqual(limit(7), 8)
            dapp.wvla_prb_set(0, 2)
            self.assertEqual(limit(7), 5)
            dapp.wvla_prb_set(0, 0)
            self.assertEqual(limit(7), 51)
