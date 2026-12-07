"""Send two synchronized LIBERO requests and a lone request through the deployed policy."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import threading

import numpy as np
from openpi_client.websocket_client_policy import WebsocketClientPolicy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--expected", type=int, choices=(1, 2), required=True)
    args = parser.parse_args()
    clients = [WebsocketClientPolicy(args.host, args.port) for _ in range(2)]
    barrier = threading.Barrier(2)

    def query(i, parallel):
        image = np.full((224, 224, 3), 60 * i, dtype=np.uint8)
        obs = {"observation/image": image, "observation/wrist_image": image,
               "observation/state": np.full(8, i * 0.1, dtype=np.float32),
               "prompt": "pick up the bowl"}
        if parallel:
            barrier.wait(timeout=10)
        result = clients[i].infer(obs)
        actions = np.asarray(result["actions"])
        if actions.ndim != 2 or actions.shape[1] != 7 or not np.isfinite(actions).all():
            raise RuntimeError(f"invalid action tensor for client {i}: {actions.shape}")
        return {"client": i, "shape": list(actions.shape), **result["server_timing"]}

    with ThreadPoolExecutor(2) as pool:
        paired = list(pool.map(lambda i: query(i, True), range(2)))
    lone = query(0, False)
    if any(row["batch_size"] != args.expected for row in paired):
        raise RuntimeError(f"unexpected paired batches: {paired}")
    if (paired[0]["batch_id"] == paired[1]["batch_id"]) != (args.expected == 2) or lone["batch_size"] != 1:
        raise RuntimeError(f"unexpected grouping: {paired}, {lone}")
    print(json.dumps({"paired": paired, "lone": lone}))


if __name__ == "__main__":
    main()
