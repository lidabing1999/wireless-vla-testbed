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
