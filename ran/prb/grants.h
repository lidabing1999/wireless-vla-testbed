#pragma once
#include <stdint.h>

typedef struct {
    uint32_t rnti, frame, slot, pusch_frame, pusch_slot, start_rb, prbs, symbols;
    uint32_t mcs, tbs_bytes, harq_pid, harq_round, bsr_bytes, scheduled_bytes;
} wvla_ul_grant;

extern int wvla_grants_enabled;
void wvla_record_grant(wvla_ul_grant grant);
