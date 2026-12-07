# Online PRB control on the RAN host

The near-real-time xApp sends an E2SM-RC Control to the gNB through FlexRIC. The DU-local dApp is a native shared library linked to the OAI MAC process. It applies the cap to each new uplink **data** grant in the default PF scheduler. The scheduler can issue fewer PRBs, respects the minimum grant size, and retains control of HARQ retransmissions, access and downlink traffic.

```sh
./bin/lab prepare ran
./bin/lab prb prepare --jobs 8
./bin/lab prb enable
./bin/lab up ran
./bin/lab prb set 8
./bin/lab prb set 24 --rnti 0x1234
./bin/lab prb set 0 --rnti 0x1234
./bin/lab prb set 0
```

Enable or disable takes effect on the next gNB start. If a gNB is already running, restart the RAN once when changing modes. Subsequent set operations run online. Zero as the RNTI selects the cell default. Clearing a UE override returns it to the cell default. A gNB restart clears the live caps. A reassigned RNTI should have its override cleared by the controller before reuse.

The private RC profile advertises style 63, action 1, control header and message format 2. The single action carries two integer parameters in order, ID 1 (RNTI) and ID 2 (maximum PRBs). Other FlexRIC xApps can use this contract. This implementation targets one monolithic E2 node on the local RIC. An E2 ACK is a transport receipt. The active radio log records `WVLA_PRB apply` and the increasing peak of actual committed data grants per policy generation as `WVLA_PRB grant`. See `.state/ran/logs/<run>/gnb.log`. The OAI build uses generated scheduler and service-model adapters without editing the upstream checkout.

## Persistent xApp control

Run `./bin/lab prb stream` on the RAN host for repeated controller decisions. Read the first JSON line and wait for `"ready":true`. Send `RNTI CAP` lines on stdin using decimal or hex RNTI; zero selects the cell default. The response for each line contains a sequence number, the requested values, E2 acknowledgement, and host monotonic start/end timestamps. FlexRIC diagnostics go to stderr. Commands are serialized and EOF shuts down the xApp. The ordinary `lab prb set` remains available for individual updates. Acknowledgement time includes the control transport. Use `prb stats` or the per-episode grant trace to verify a subsequent eligible grant.

## Actual uplink grants

Run `lab prb prepare` to build the instrumented gNB. `lab prb telemetry on` enables collection on the next radio start. `lab prb stats --ue 1 --window-ms 1000` returns the UE's current RRC association and committed PUSCH grants in that interval. Add `--raw` for MAC decision timestamps, DCI and PUSCH frame/slot, RNTI, RB start/length, symbols, MCS, TBS, HARQ process/round and the scheduler's buffer estimate. `lab prb set 8 --ue 1` resolves the RNTI from the UE's own latest connected state. `lab prb telemetry off` disables recording on the next start.

Each radio session uses a 10 MiB memory-mapped ring of 131072 grants. Queries report overwritten history and whether the requested window is truncated. TBS is scheduled transport-block size. PRB-symbols include retransmissions, which are counted separately and can exceed the new-grant cap. MAC decision timestamps use the RAN host monotonic clock. A grant identifies a UE and a scheduling occasion. TCP payload attribution requires additional segment/byte mapping.
