"""Join RPC, edge dispatch, MAC decisions and actual action consumption by request."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
import csv
import json
from pathlib import Path

import grants
from common import write_file

# Assumption for extrapolating pre/post offset probes, including separate host oscillators.
RELATIVE_DRIFT_PPM = 200


def events(path):
    if not path.exists():
        return []
    with path.open() as f:
        return [json.loads(line) for line in f if line.strip()]


def one_way(request, edge, probes):
    if not probes or "receive_ns" not in edge or "reply_ns" not in edge:
        return None
    tx, rx = request["tx_ns"], request["rx_ns"]
    arrive, reply = edge["receive_ns"], edge["reply_ns"]
    # The server's monotonic clock equals the client's plus an unknown offset.
    # Causality bounds that offset on each probe, without assuming symmetric paths.
    lo, hi = reply - rx, arrive - tx
    for p in probes:
        distance = max(abs(t - q) for t in (tx, rx) for q in (p["tx_ns"], p["rx_ns"]))
        guard = (distance * RELATIVE_DRIFT_PPM + 999999) // 1000000
        lo = max(lo, p["reply_ns"] - p["rx_ns"] - guard)
        hi = min(hi, p["receive_ns"] - p["tx_ns"] + guard)
    if lo > hi:
        return {"status": "inconsistent_clocks"}
    return {"status": "bounded", "up_ms": [(arrive - tx - hi) / 1e6, (arrive - tx - lo) / 1e6],
            "down_ms": [(rx - reply + lo) / 1e6, (rx - reply + hi) / 1e6],
            "offset_width_ms": (hi - lo) / 1e6, "assumed_relative_drift_ppm": RELATIVE_DRIFT_PPM}


def begin_radio(site, ue):
    session = grants.active(site)
    return session, grants.binding(session, ue), grants.cursor(session)


def save_radio(site, ue, run, capture):
    session, start, cursor = capture
    try:
        end = grants.binding(session, ue)
        if session != grants.active(site) or end != start:
            raise ValueError("radio session or UE association changed during the episode")
        meta, rows = grants.read(session, cursor, start["rnti"])
        with (run / "grants.csv").open("w", newline="") as out:
            fields = [k for k in grants.FIELDS if k != "policy"] + ["cap_at_emit", "policy_generation"]
            writer = csv.DictWriter(out, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        meta.update(status="partial" if meta["window_truncated"] else "complete", binding=start,
                    first_cursor=cursor, count=len(rows))
    except (OSError, ValueError) as exc:
        meta = dict(status="unavailable", reason=str(exc), session=session.name, binding=start)
    write_file(run / "grant-window.json", json.dumps(meta, indent=2))


def write_requests(run):
    trace = events(run / "trace.jsonl")
    control = events(run / "control.jsonl")
    executions = defaultdict(list)
    for tick in control:
        if tick.get("executed_request") is not None:
            executions[tick["executed_request"]].append(tick)
    supports_adoption = any("executed_request" in t for t in control)
    probes = defaultdict(list)
    for event in trace:
        if event["event"] == "clock_probe":
            probes[event["instance"]].append(event)
    radio = None
    grant_rows, grant_times = [], []
    if (run / "grant-window.json").exists():
        radio = json.loads((run / "grant-window.json").read_text())
        if radio["status"] == "complete":
            with (run / "grants.csv").open() as f:
                grant_rows = [{k: int(v) for k, v in r.items()} for r in csv.DictReader(f)]
            grant_times = [r["mono_ns"] for r in grant_rows]
    rows = []
    for rpc in trace:
        if rpc["event"] not in ("infer", "infer_error"):
            continue
        seq = rpc.get("control_request", rpc["number"])
        ticks = executions.get(seq, [])
        obs_ns = rpc.get("observed_ns")
        first = ticks[0]["start_ns"] if ticks else None
        edge = rpc.get("edge") or {}
        received = rpc.get("rx_ns")
        tx = rpc.get("tx_ns")
        state = ("rpc_error" if rpc["event"] == "infer_error" else "adopted" if first is not None
                 else "returned_unused" if supports_adoption and seq is not None else "adoption_unobserved")
        row = {"request_id": rpc.get("request_id"), "client_number": rpc["number"], "status": state,
               "observed_ns": obs_ns, "tx_ns": tx, "rx_ns": received, "buffer_steps": rpc.get("buffer_steps"),
               "first_action_ns": first, "first_action_tick": ticks[0]["tick"] if ticks else None,
               "first_action_index": ticks[0]["action_index"] if ticks else None,
               "used_steps": len(ticks) if supports_adoption else None, "returned_steps": rpc.get("returned_steps"),
               "age_at_first_action_ms": (first - obs_ns) / 1e6 if first is not None and obs_ns is not None else None,
               "uplink_payload_bytes": rpc.get("observation_bytes"), "downlink_payload_bytes": rpc.get("response_bytes"),
               "edge": edge, "one_way": None, "transport_residual_ms": None, "ul_grants_in_rpc_window": None}
        if tx is not None and received is not None:
            row["one_way"] = one_way(rpc, edge, probes[edge.get("instance")])
            if "reply_ns" in edge and "receive_ns" in edge:
                row["transport_residual_ms"] = ((received - tx) - (edge["reply_ns"] - edge["receive_ns"])) / 1e6
            if radio and radio["status"] == "complete":
                i, j = bisect_left(grant_times, tx), bisect_right(grant_times, received)
                row["ul_grants_in_rpc_window"] = dict(rnti=radio["binding"]["rnti"],
                                                     **grants.summary(grant_rows[i:j]))
        rows.append(row)
    write_file(run / "requests.jsonl", "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows))
    return rows
