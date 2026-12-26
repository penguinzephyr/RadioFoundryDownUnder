// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
#ifndef RFOUNDRY_P25_MOTOROLA_H
#define RFOUNDRY_P25_MOTOROLA_H

#include "../config.h"
#if CONFIG_P25_ALIAS
#include <stdbool.h>
#include <stdint.h>


// Space for the longest supported alias, its identity and CRC, and final block padding.
#define P25_MOTO_BYTES 60
#define P25_MOTO_BLOCKS 7

typedef struct {
	uint32_t at;
	uint16_t group, mask;
	uint8_t seq, count;
	bool header;
	uint8_t data[P25_MOTO_BYTES];
} p25_moto_t;

typedef struct {
	uint32_t wacn, src;
	uint16_t sys, group;
	char text[15];
} p25_moto_name_t;

// Feed a CRC/FEC-checked LC word or MAC message. A completed, CRC-validated name is returned once.
bool p25_moto_lc(p25_moto_t *a, const uint8_t lc[9], uint32_t tick, p25_moto_name_t *out);
bool p25_moto_mac(p25_moto_t *a, const uint8_t *m, uint8_t len, uint32_t tick, p25_moto_name_t *out);
#endif
#endif
