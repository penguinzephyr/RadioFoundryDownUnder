// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Frequency lists a sweep can use instead of a range: P25 Site Finder's NSW preset and Signal Finder's presets. Each
// list is a region's published control channels or band plan; add a region by adding a list
// (docs/spec/signal-finder.md 4)
#ifndef RFOUNDRY_FINDER_PRESETS_H
#define RFOUNDRY_FINDER_PRESETS_H
#include "ui/i18n.h"
#include <stdint.h>

typedef struct {
	tr_id_t name;
	uint8_t modes;		// the modes the list is for (FINDER_BIT); a sweep may still try others
	uint16_t count;
	const uint32_t *hz;	// ascending
} finder_preset_t;

enum { FINDER_PRESET_NSW_PSN, FINDER_PRESET_VIC_PSN, FINDER_PRESET_AU_UHF_CB, FINDER_PRESETS };
extern const finder_preset_t finder_presets[FINDER_PRESETS];
#endif
