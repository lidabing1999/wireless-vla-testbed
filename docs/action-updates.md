# Action update strategies

Run the same arm task with either controller on the RAN/simulator host.

```sh
./bin/lab sim run bowl --clock realtime --action-update chunk --replan-steps 5
./bin/lab sim run bowl --clock realtime --action-update prefetch --replan-steps 5 --prefetch-lead 2
```

Both options also work on `lab sim multi`, which uses the realtime clock. The default `chunk` controller consumes a chunk before requesting another. With `prefetch`, the controller snapshots the current observation when the number of actions remaining reaches the lead. It executes remaining actions while that inference runs. At the next control tick after a response, it skips one prefix action for each previous policy action committed since the snapshot and replaces the remaining queue with the following actions. Hold ticks preserve the last gripper command and do not consume a prefix index. At most one request is in flight for an arm. This rule aligns action indices approximately; the newly predicted prefix can differ from the actions actually executed.

`condition.json` records the strategy and lead. `control.jsonl` identifies the request and index of the action actually executed, the pending request, skipped prefix and replaced queue length. `timing.json` counts policy steps taken while a request was pending. These fields allow a direct check of overlap on completed or horizon-limited trials.
