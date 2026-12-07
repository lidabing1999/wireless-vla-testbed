# GPU request batching

On the host running the edge policy, set a maximum number of observations per model call and the time the earliest request can wait for additional arrivals.

```sh
./bin/lab batch 2 --wait-ms 40
./bin/lab up edge
```

The server combines observations from independent WebSocket clients on one GPU. It stacks the transformed observations, calls the pinned pi0.5 LIBERO JAX sampler once, then sends each client its own action tensor. A lone request runs when the collection window expires. Requests queued behind an active inference may wait longer than the collection window. Each response includes `server_timing.batch_id`, `batch_size`, `queue_ms`, and `infer_ms`. Changing batch settings recreates the policy container and starts a fresh model instance. The first inference at a new batch shape can trigger JAX compilation.

Use `./bin/lab batch 1` followed by `./bin/lab up edge` for immediate single-request inference. To test two clients, run `experiments/probe_gpu_batch.py --expected 2` with the OpenPI client installed and the policy endpoint reachable. Set `--expected 1` for the single-request configuration.
