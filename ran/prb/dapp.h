#pragma once
#include <stdint.h>

enum { WVLA_PRB_STYLE = 63, WVLA_PRB_ACTION = 1 };
void wvla_prb_set(uint16_t rnti, unsigned cap);
uint64_t wvla_prb_policy(uint16_t rnti);
int wvla_prb_limit(uint64_t policy, int floor, int available);
void wvla_prb_grant(uint16_t rnti, uint64_t policy, int rb);
