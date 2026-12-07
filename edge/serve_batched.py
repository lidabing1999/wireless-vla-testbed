"""Serve the pinned LIBERO pi0.5 checkpoint through the OpenPI WebSocket protocol."""
import asyncio
import contextlib
import logging
import os
import sys
import time

import jax
import jax.numpy as jnp
import numpy as np
from openpi.models.model import Observation
from openpi.serving.websocket_policy_server import _health_check
from openpi_client import msgpack_numpy
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed
from microbatch import Microbatcher

sys.path.insert(0, "/app/scripts")
from serve_policy import EnvMode, create_default_policy


def model_batch(policy, observations):
    if len(observations) == 1:
        return [policy.infer(observations[0])]
    rows, indices, results = [], [], [None] * len(observations)
    for i, obs in enumerate(observations):
        try:
            transformed = policy._input_transform(jax.tree.map(lambda x: x, obs))
            rows.append(transformed)
            indices.append(i)
        except Exception as exc:
            results[i] = exc
    if rows:
        inputs = jax.tree.map(lambda *values: jnp.stack(values), *rows)
        policy._rng, key = jax.random.split(policy._rng)
        start = time.monotonic()
        actions = np.asarray(policy._sample_actions(key, Observation.from_dict(inputs), **policy._sample_kwargs))
        infer_ms = (time.monotonic() - start) * 1000
        states = np.asarray(inputs["state"])
        for i, state, action in zip(indices, states, actions):
            result = policy._output_transform({"state": state, "actions": action})
            result["policy_timing"] = {"infer_ms": infer_ms}
            results[i] = result
    return results


async def main():
    policy = create_default_policy(EnvMode.LIBERO)
    if policy._is_pytorch_model:
        raise ValueError("the batched LIBERO server requires the pinned JAX checkpoint")
    batches = Microbatcher(lambda rows: model_batch(policy, rows),
                           int(os.environ["VLA_BATCH_SIZE"]), int(os.environ["VLA_BATCH_WAIT_MS"]))

    async def handle(ws):
        packer = msgpack_numpy.Packer()
        await ws.send(packer.pack(policy.metadata))
        previous = None
        try:
            while True:
                start = time.monotonic()
                obs = msgpack_numpy.unpackb(await ws.recv())
                reply = await batches.submit(obs)
                if previous is not None:
                    reply["server_timing"]["prev_total_ms"] = previous
                await ws.send(packer.pack(reply))
                previous = (time.monotonic() - start) * 1000
        except ConnectionClosed:
            pass
        except Exception as error:
            logging.exception("Policy request failed")
            await ws.send(f"Policy request failed: {type(error).__name__}")
            await ws.close(code=1011, reason="Policy request failed")

    worker = asyncio.create_task(batches.run())
    try:
        async with serve(handle, "0.0.0.0", 8000, compression=None, max_size=None,
                         process_request=_health_check) as server:
            await server.serve_forever()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
