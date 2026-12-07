"""Trace LIBERO steps and OpenPI client timing on the same monotonic clock."""
import json
import os
import runpy
import sys
import threading
import time
import uuid
from pathlib import Path

from libero.libero import benchmark
from libero.libero.envs import OffScreenRenderEnv
from openpi_client import msgpack_numpy
from openpi_client.websocket_client_policy import WebsocketClientPolicy

trace_path = Path(sys.argv[1])
entrypoint = sys.argv[2]
sys.argv = sys.argv[2:]
state_index = int(os.environ.get("LIBERO_INIT_INDEX", "0"))
run_id = os.environ.get("VLA_RUN_ID") or uuid.uuid4().hex
arm_id = os.environ.get("VLA_ARM_ID", "1")
clients = []
original_connect = WebsocketClientPolicy.__init__
original_states = benchmark.Benchmark.get_task_init_states
original_step = OffScreenRenderEnv.step
step_number = 0
request_number = 0
trace_lock = threading.Lock()


def record(event, **fields):
    with trace_lock:
        trace.write(json.dumps({"event": event, **fields}) + "\n")


def select_state(self, task_id):
    return [original_states(self, task_id)[state_index]]


def clock_probes(client):
    for _ in range(4):
        packet = client._packer.pack({"wvla_clock": 1})
        sent = time.monotonic_ns()
        client._ws.send(packet)
        payload = client._ws.recv(timeout=4)
        received = time.monotonic_ns()
        reply = msgpack_numpy.unpackb(payload)
        record("clock_probe", instance=reply["instance"], tx_ns=sent, rx_ns=received,
               receive_ns=reply["receive_ns"], reply_ns=reply["reply_ns"])


def traced_connect(self, *args, **kwargs):
    original_connect(self, *args, **kwargs)
    if self.get_server_metadata().get("wvla_trace_version") == 1:
        clock_probes(self)
        clients.append(self)


def timed_infer(self, observation, observed_ns=None, buffer_steps=None, control_request=None):
    global request_number
    request_number += 1
    step_at_start = step_number
    start = time.monotonic_ns()
    rid = f"{run_id}/{arm_id}/{request_number}"
    capable = self.get_server_metadata().get("wvla_trace_version") == 1
    message = {"wvla_request": {"id": rid, "buffer_steps": buffer_steps}, "observation": observation} if capable else observation
    data = self._packer.pack(message)
    packed = time.monotonic_ns()
    tx_wall = time.time_ns()
    try:
        self._ws.send(data)
        reply = self._ws.recv()
        rx_wall = time.time_ns()
        received = time.monotonic_ns()
        if isinstance(reply, str):
            raise RuntimeError(f"Error in inference server:\n{reply}")
        response = msgpack_numpy.unpackb(reply)
        edge = response.get("server_timing") or {}
        if capable and edge.get("request_id") != rid:
            raise ValueError("edge response request ID mismatch")
    except Exception:
        record("infer_error", number=request_number, request_id=rid, control_request=control_request,
               observed_ns=observed_ns, buffer_steps=buffer_steps, start_ns=start, tx_ns=packed, end_ns=time.monotonic_ns())
        raise
    end = time.monotonic_ns()
    record(
        "infer",
        number=request_number, request_id=rid, observed_ns=observed_ns, buffer_steps=buffer_steps,
        control_request=control_request, tx_ns=packed, rx_ns=received, edge=edge,
        step=step_at_start,
        start_ns=start,
        end_ns=end,
        tx_wall_ns=tx_wall,
        rx_wall_ns=rx_wall,
        wire_interval_ns=received-packed,
        pack_ns=packed-start,
        unpack_ns=end-received,
        observation_bytes=len(data),
        response_bytes=len(reply),
        returned_steps=len(response["actions"]),
        server_infer_ms=(response.get("server_timing") or {}).get("infer_ms"),
        server_batch_id=(response.get("server_timing") or {}).get("batch_id"),
        server_batch_size=(response.get("server_timing") or {}).get("batch_size"),
        server_queue_ms=(response.get("server_timing") or {}).get("queue_ms"),
    )
    return response


def timed_step(self, action):
    global step_number
    step_number += 1
    start = time.monotonic_ns()
    sim_start = float(self.sim.data.time)
    result = original_step(self, action)
    end = time.monotonic_ns()
    record(
        "step",
        number=step_number,
        start_ns=start,
        end_ns=end,
        sim_start_s=sim_start,
        sim_end_s=float(self.sim.data.time),
        done=bool(result[2]),
    )
    return result


benchmark.Benchmark.get_task_init_states = select_state
WebsocketClientPolicy.__init__ = traced_connect
WebsocketClientPolicy.infer = timed_infer
WebsocketClientPolicy.infer_with_context = timed_infer
OffScreenRenderEnv.step = timed_step
with trace_path.open("w", buffering=1) as trace:
    record("configuration", initial_state_index=state_index, run_id=run_id, arm_id=arm_id)
    runpy.run_path(entrypoint, run_name="__main__")
    for client in clients:
        try:
            clock_probes(client)
        except Exception as error:
            record("clock_probe_error", error=type(error).__name__)
