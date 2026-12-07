#include "dapp.h"
#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>

/* E2 writes policies. The MAC scheduler reads one immutable generation per grant. */
static _Atomic uint64_t policies[UINT16_MAX + 1], generation;
static uint64_t last_policy[UINT16_MAX + 1];
static unsigned peak[UINT16_MAX + 1];

void wvla_prb_set(uint16_t rnti, unsigned cap)
{
    uint64_t serial = atomic_fetch_add(&generation, 1) + 1;
    atomic_store(&policies[rnti], (serial << 16) | cap);
    fprintf(stderr, "WVLA_PRB apply generation=%" PRIu64 " rnti=%u cap=%u\n", serial, rnti, cap);
}

uint64_t wvla_prb_policy(uint16_t rnti)
{
    uint64_t own = atomic_load(&policies[rnti]);
    return (uint16_t)own ? own : atomic_load(&policies[0]);
}

int wvla_prb_limit(uint64_t policy, int floor, int available)
{
    int cap = (uint16_t)policy;
    if (cap == 0 || cap >= available) return available;
    return cap < floor ? floor : cap;
}

/* Called only on the MAC scheduling thread, after successful commit. */
void wvla_prb_grant(uint16_t rnti, uint64_t policy, int rb)
{
    if (!policy) return;
    if (last_policy[rnti] != policy) {
        last_policy[rnti] = policy;
        peak[rnti] = 0;
    }
    if ((unsigned)rb > peak[rnti]) {
        peak[rnti] = rb;
        fprintf(stderr, "WVLA_PRB grant generation=%" PRIu64 " rnti=%u cap=%u peak=%d\n",
                policy >> 16, rnti, (unsigned)(uint16_t)policy, rb);
    }
}
