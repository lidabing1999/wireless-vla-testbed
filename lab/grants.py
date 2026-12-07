"""Read committed OAI uplink grants from the bounded, single-writer MAC trace."""
import json
import mmap
from pathlib import Path
import re
import struct
import time

from common import RUNTIME, write_file

HEADER = struct.Struct("<QQQ")
ROW = struct.Struct("<QQQ14I")
FIELDS = ("seq", "mono_ns", "policy", "rnti", "frame", "slot", "pusch_frame", "pusch_slot",
          "start_rb", "prbs", "symbols", "mcs", "tbs_bytes", "harq_pid", "harq_round",
          "bsr_bytes", "scheduled_bytes")
MAGIC = 0x31544e4152474c55


def directory(site):
    return RUNTIME / "ran/telemetry" / site["project"]


def active(site):
    pointer = directory(site) / "active.json"
    try:
        info = json.loads(pointer.read_text())
        if Path("/proc/sys/kernel/random/boot_id").read_text().strip() == info["boot_id"] and (
            Path(f"/proc/{info['pid']}/stat").read_text().split(") ", 1)[1].split()[19] == info["start_ticks"]
        ):
            return pointer.parent / info["session"]
    except FileNotFoundError:
        pass
    raise ValueError("no active gNB grant trace for this site")


def publish(session, pid):
    path = session.parent / "active.json"
    info = dict(session=session.name, pid=pid, boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                start_ticks=Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].split()[19])
    write_file(path, json.dumps(info), 0o644)
    return path


class Association:
    """Observe the UE's own RRC state transitions without exposing the private UE log."""
    states = re.compile(rb"RNTI 0x([0-9a-f]+) State = NR_RRC_(\w+)", re.I)

    def __init__(self, session, slot, namespace, log):
        self.path = session / f"ue-{slot}.json"
        self.namespace = namespace
        self.log = log.open("rb")
        self.partial = b""
        self.generation = 0

    def poll(self):
        lines = (self.partial + self.log.read()).split(b"\n")
        self.partial = lines.pop()
        for line in lines:
            m = self.states.search(line)
            if m:
                self.generation += 1
                rnti = int(m[1], 16) if m[2].upper() == b"CONNECTED" else None
                write_file(self.path, json.dumps(dict(namespace=self.namespace, rnti=rnti,
                           generation=self.generation, seen_ns=time.monotonic_ns())), 0o644)


def binding(session, ue):
    try:
        info = json.loads((session / f"ue-{ue}.json").read_text())
    except FileNotFoundError:
        raise ValueError(f"no RRC association recorded for UE {ue}") from None
    if not info["rnti"]:
        raise ValueError(f"UE {ue} is disconnected")
    return info


def cursor(session):
    with (session / "grants.bin").open("rb") as file:
        magic, _, end = HEADER.unpack(file.read(HEADER.size))
    if magic != MAGIC:
        raise ValueError("unknown grant trace format")
    return end


def read(session, after=0, rnti=None, start_ns=0, end_ns=None):
    with (session / "grants.bin").open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as buf:
        magic, cap, end = HEADER.unpack_from(buf)
        if magic != MAGIC or cap < 2 or len(buf) != HEADER.size + cap * ROW.size:
            raise ValueError("invalid grant trace format")
        if not 0 <= after <= end:
            raise ValueError("grant cursor belongs to a different session")
        # Leave a spare slot because the producer can be filling the next entry.
        first = max(after + 1, end - cap + 2, 1)
        oldest = first
        def offset(seq):
            return HEADER.size + (seq - 1) % cap * ROW.size
        # Binary search the time window while the ring still covers this range.
        low, high = first, end + 1
        while low < high:
            mid = (low + high) // 2
            if struct.unpack_from("<Q", buf, offset(mid) + 8)[0] < start_ns:
                low = mid + 1
            else:
                high = mid
        rows = []
        for seq in range(low, end + 1):
            vals = ROW.unpack_from(buf, offset(seq))
            if vals[0] != seq:
                raise ValueError("grant trace wrapped during read; retry a shorter window")
            if end_ns is not None and vals[1] > end_ns:
                break
            if rnti is None or vals[3] == rnti:
                row = dict(zip(FIELDS, vals))
                policy = row.pop("policy")
                row.update(cap_at_emit=policy & 65535, policy_generation=policy >> 16)
                rows.append(row)
        if low <= end and HEADER.unpack_from(buf)[2] - low >= cap - 1:
            raise ValueError("grant trace wrapped during read; retry with a newer cursor")
        lost = max(0, first - after - 1)
        truncated = bool(lost and (not start_ns or ROW.unpack_from(buf, offset(oldest))[1] > start_ns))
    return {"session": session.name, "cursor": end, "records_evicted_since_cursor": lost,
            "window_truncated": truncated}, rows


def summary(rows):
    return {"grants": len(rows), "new_grants": sum(r["harq_round"] == 0 for r in rows),
            "retx_grants": sum(r["harq_round"] > 0 for r in rows),
            "prb_symbols": sum(r["prbs"] * r["symbols"] for r in rows),
            "new_tbs_bytes": sum(r["tbs_bytes"] for r in rows if not r["harq_round"]),
            "retx_tbs_bytes": sum(r["tbs_bytes"] for r in rows if r["harq_round"]),
            "peak_prbs": max((r["prbs"] for r in rows), default=None),
            "peak_new_prbs": max((r["prbs"] for r in rows if not r["harq_round"]), default=None),
            "retx_prb_symbols": sum(r["prbs"] * r["symbols"] for r in rows if r["harq_round"]),
            "last_mcs": rows[-1]["mcs"] if rows else None,
            "last_estimated_bsr_bytes": rows[-1]["bsr_bytes"] if rows else None}
