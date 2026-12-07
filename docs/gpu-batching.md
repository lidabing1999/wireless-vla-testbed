# GPU request batching

Use `./bin/lab dispatch status` on the edge host to read the running policy instance, configuration revision, pending request IDs and buffer lengths, and active or last batch. `./bin/lab dispatch set 2 --wait-ms 40 --order fifo` changes dispatch online. A running batch finishes with its recorded revision. A collection window already in progress is re-evaluated immediately. This host-local Unix socket is available to the operator inside the policy container. Live settings last for the lifetime of the model process.

`--order least-buffer` selects the queued observation that reported the fewest remaining policy actions when sampled. Equal values retain arrival order. Legacy clients omit this value and follow known values in this mode. The sample can be stale by dispatch time. Responses identify the policy instance, revision, actual ready count and members of the chosen batch. To exercise a genuine two-candidate choice with a warmed model, run `docker exec -i <policy-container> /.venv/bin/python - < experiments/probe_dispatch.py` on an idle edge host.

On the host running the edge policy, set a maximum number of observations per model call and the time the earliest request can wait for additional arrivals.

```sh
./bin/lab batch 2 --wait-ms 40
./bin/lab up edge
```

The server combines observations from independent WebSocket clients on one GPU. It stacks the transformed observations, calls the pinned pi0.5 LIBERO JAX sampler once, then sends each client its own action tensor. A lone request runs when the collection window expires. Requests queued behind an active inference may wait longer than the collection window. Each response includes `server_timing.batch_id`, `batch_size`, `queue_ms`, and `infer_ms`. Changing batch settings recreates the policy container and starts a fresh model instance. The first inference at a new batch shape can trigger JAX compilation.

Use `./bin/lab batch 1` followed by `./bin/lab up edge` for immediate single-request inference. To test two clients, run `experiments/probe_gpu_batch.py --expected 2` with the OpenPI client installed and the policy endpoint reachable. Set `--expected 1` for the single-request configuration.
