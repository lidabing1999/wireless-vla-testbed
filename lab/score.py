"""Score an episode or a group against explicit budgets and count shared work once."""
import csv
import json
import math
from collections import Counter
from pathlib import Path
from statistics import median

from requests_trace import events


def quantiles(values):
    if not values:
        return None
    vals = sorted(values)
    return {"n": len(vals), "median": median(vals), "p95": vals[math.ceil(.95 * len(vals)) - 1]}


def resolve(inputs):
    runs, missing = [], []
    for source in inputs:
        root = Path(source).resolve()
        if (root / "condition.json").exists():
            runs.append(root)
        elif (root / "summary.json").exists():
            for arm in json.loads((root / "summary.json").read_text())["arms"]:
                if arm.get("run_dir"):
                    runs.append((root / arm["run_dir"]).resolve())
                else:
                    missing.append({"group": root.name, "ue": arm["ue"]})
        else:
            raise ValueError(f"expected an episode or multi-UE group: {root}")
    if len(set(runs)) != len(runs):
        raise ValueError("an episode was supplied more than once")
    return runs, missing


def score(inputs, update_ms=None, task_s=None):
    for v in (update_ms, task_s):
        if v is not None and (not math.isfinite(v) or v <= 0):
            raise ValueError("budgets must be positive and finite")
    runs, missing = resolve(inputs)
    batches, grants_seen, arms = {}, set(), []
    captured = prb_symbols = retx_symbols = 0
    for run in runs:
        cond = json.loads((run / "condition.json").read_text())
        if not (run / "requests.jsonl").exists():
            raise ValueError(f"run lab sim requests on {run} first")
        req = events(run / "requests.jsonl")
        ticks = [t for t in events(run / "control.jsonl") if t["action"] != "warmup"]
        results = list(run.glob("task*.json"))
        result = json.loads(results[0].read_text()) if len(results) == 1 else {}
        success = result.get("success") if result.get("error") is None else None
        span = (ticks[0]["start_ns"], ticks[-1]["end_ns"]) if ticks else None
        elapsed = (span[1] - span[0]) / 1e9 if span else None
        ages = [r["age_at_first_action_ms"] for r in req if r["age_at_first_action_ms"] is not None]
        status = Counter(r["status"] for r in req)
        measurable = len(req) - status["adoption_unobserved"] - (status["adopted"] - len(ages))
        arm = {"run": run.name, "ue": cond.get("ue"), "init_state": cond.get("init_state"),
               "success": success, "elapsed_s": elapsed, "requests": len(req), "request_outcomes": dict(status),
               "first_action_age_ms": quantiles(ages), "hold_ticks": sum(t["action"] == "hold" for t in ticks)}
        if update_ms is not None:
            arm["useful_within_budget"] = {"on_time": sum(age <= update_ms for age in ages),
                                          "scorable": measurable, "unknown": len(req)-measurable}
        if task_s is not None:
            arm["task_on_time"] = (success and elapsed <= task_s) if success is not None and elapsed is not None else None
        missing_edge = 0
        for row in req:
            edge = row["edge"]
            if not edge.get("instance") or "dispatch_ns" not in edge or "finished_ns" not in edge:
                missing_edge += 1
                continue
            key = edge["instance"], edge["batch_id"]
            val = (edge["finished_ns"]-edge["dispatch_ns"], len(edge["members"]), edge["ready_count"], edge["revision"])
            if key in batches and batches[key] != val:
                raise ValueError(f"conflicting dispatch receipts in {run}")
            batches[key] = val
        arm["requests_without_edge_receipt"] = missing_edge
        window = run / "grant-window.json"
        arm["radio_capture"] = "unobserved"
        if window.exists():
            meta = json.loads(window.read_text())
            arm["radio_capture"] = meta["status"] if span else "unknown_task_interval"
            if span and meta["status"] == "complete":
                captured += 1
                with (run / "grants.csv").open() as f:
                    for row in csv.DictReader(f):
                        if not span[0] <= int(row["mono_ns"]) <= span[1]:
                            continue
                        key = meta["session"], int(row["rnti"]), int(row["seq"])
                        if key in grants_seen:
                            continue
                        grants_seen.add(key)
                        cost = int(row["prbs"]) * int(row["symbols"])
                        prb_symbols += cost
                        if int(row["harq_round"]):
                            retx_symbols += cost
        arms.append(arm)
    return {"update_budget_ms": update_ms, "task_deadline_s": task_s, "arms": arms, "missing_arms": missing,
            "task_results": {"succeeded": sum(a["success"] is True for a in arms),
                             "observed": sum(a["success"] is not None for a in arms), "expected": len(arms)+len(missing)},
            "observed_gpu": {"instances": len({k[0] for k in batches}), "unique_batches": len(batches),
                             "service_ms": sum(x[0] for x in batches.values())/1e6,
                             "dispatched_sizes": dict(Counter(x[1] for x in batches.values())),
                             "decisions_with_choice": sum(x[2] > x[1] for x in batches.values())},
            "observed_ul": {"complete_episodes": captured, "unique_grants": len(grants_seen) if captured else None,
                            "prb_symbols": prb_symbols if captured else None,
                            "retx_prb_symbols": retx_symbols if captured else None}}
