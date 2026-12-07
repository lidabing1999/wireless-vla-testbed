"""Run inside the policy container to verify FIFO and buffer-aware selection on the real model."""
from concurrent.futures import ThreadPoolExecutor
import json
import socket
import time
import uuid

import numpy as np
from openpi_client.websocket_client_policy import WebsocketClientPolicy


def control(op, **args):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(4)
        sock.connect("/tmp/wvla-dispatch.sock")
        sock.sendall((json.dumps(dict(op=op, **args)) + "\n").encode())
        with sock.makefile("r") as f:
            result = json.loads(f.readline())
    if not result["ok"]:
        raise RuntimeError(result["error"])
    return result["state"]


def queued(request_id):
    stop = time.monotonic() + 0.9
    while time.monotonic() < stop:
        if any(r["id"] == request_id for r in control("status")["pending"]):
            return
        time.sleep(0.005)
    raise RuntimeError("requests did not queue within the configured collection window")


def main():
    clients = [WebsocketClientPolicy("127.0.0.1", 8000) for _ in range(2)]
    original = control("status")
    if original["active"] or original["pending"]:
        raise RuntimeError("run this controlled probe with an idle policy")
    image = np.zeros((224, 224, 3), dtype=np.uint8)
    obs = {"observation/image": image, "observation/wrist_image": image,
           "observation/state": np.zeros(8, dtype=np.float32), "prompt": "pick up the bowl"}
    out = {}
    try:
        with ThreadPoolExecutor(2) as pool:
            for order in ("fifo", "least-buffer"):
                control("set", size=3, wait_ms=1000, order="fifo")
                fs = []
                for client, buffer in zip(clients, (4, 0)):
                    key = uuid.uuid4().hex
                    fs.append(pool.submit(client.infer, {"wvla_request": {"id": key, "buffer_steps": buffer},
                                                         "observation": obs}))
                    queued(key)
                state = control("set", size=1, wait_ms=0, order=order)
                receipts = [f.result(timeout=60)["server_timing"] for f in fs]
                first = min(range(2), key=lambda i: receipts[i]["dispatch_ns"])
                if first != (0 if order == "fifo" else 1) or receipts[first]["ready_count"] != 2:
                    raise RuntimeError(f"unexpected selection: {receipts}")
                if any(r["revision"] != state["revision"] or r["instance"] != original["instance"] for r in receipts):
                    raise RuntimeError("policy instance or revision changed")
                out[order] = receipts
    finally:
        control("set", size=original["size"], wait_ms=original["wait_ms"], order=original["order"])
    print(json.dumps(out))


if __name__ == "__main__":
    main()
