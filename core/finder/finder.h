// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Signal Finder: a receive-only sweep that tries each enabled mode on each frequency and lists what it identified
// (docs/spec/signal-finder.md). The sweep is generic; a mode module (finder_mode_t) says whether the radio can receive
// its mode, opens a look on one frequency, reports a signal and, at the end of the look, fills in a hit. The radio
// task drives it (core/radio/radio_sm.c finder_tick): it tunes, then for each mode opens, dwells and closes.
#ifndef RFOUNDRY_FINDER_H
#define RFOUNDRY_FINDER_H
#include <stdbool.h>
#include <stdint.h>
#include "hal_air.h"

// The modes, in the order a frequency is tried. FM is last: a carrier no digital mode named is listed as FM
typedef enum { FINDER_P25, FINDER_NXDN, FINDER_YSF, FINDER_DMR, FINDER_FM, FINDER_MODES } finder_mode_id_t;
#define FINDER_BIT(m) (1u << (m))
#define FINDER_ALL ((uint8_t)(FINDER_BIT(FINDER_MODES) - 1u))

#define FINDER_MAX 48u		// hits kept; later ones count in status.dropped
#define FINDER_STEP_MIN 2500u
#define FINDER_SETTLE_MS 50u	// after a retune, before the first look

// What a mode identified on a frequency. One hit per frequency and identity: a second look that finds the same
// thing adds to seen and keeps the stronger RSSI
typedef struct {
	uint32_t hz;
	int16_t rssi;
	uint8_t mode;		// finder_mode_id_t
	uint8_t seen;
	union {
		struct { uint32_t wacn; uint16_t nac, sysid; uint8_t rfss, site; } p25;
		struct { uint8_t ran; uint16_t src, dst; bool group; } nxdn;	// the last call heard
		struct { uint8_t dgid; char src[11]; } ysf;			// the last caller heard
		struct { uint8_t cc, ts; uint32_t src, dst; } dmr;
		struct { uint16_t tone; } fm;					// 0: no tone measured
	} id;
} finder_hit_t;

typedef struct finder_mode {
	uint8_t id;		// finder_mode_id_t
	uint16_t dwell_ms;	// the first look
	uint16_t hold_ms;	// the look once signal() says something of this mode is there
	// The radio can receive this mode through air (NULL for modes that don't use the air interface)
	bool (*can)(const hal_air_t *air);
	bool (*open)(const hal_air_t *air, uint32_t hz);
	bool (*signal)(void);
	// The look's end: true and *out filled when the mode identified something. rssi: the receiver's, at the end
	bool (*close)(int16_t rssi, finder_hit_t *out);
} finder_mode_t;

typedef struct {
	uint32_t start, end, step, hz;	// step 0: a preset's list
	uint32_t checked, total;
	uint16_t dropped;
	uint8_t modes;			// the modes asked for and the radio can receive
	uint8_t asked;			// the modes asked for
	uint8_t mode;			// the mode looking now (FINDER_MODES between frequencies)
	uint8_t count;
	int8_t preset;			// -1: a range
	bool held, scanning, failed;
} finder_status_t;

// The modes built in (finder_modes.c). NULL entries: the mode isn't in this build
extern const finder_mode_t *const finder_modes[FINDER_MODES];

// Which of modes this radio can receive (air: board.air)
uint8_t finder_receivable(const hal_air_t *air, uint8_t modes);

// A sweep of start..end in step Hz, or of a preset's list (finder_presets.h). False: nothing to sweep (no mode the radio
// can receive, a bad range, a sweep already held)
bool finder_begin(const hal_air_t *air, uint8_t modes, uint32_t start, uint32_t end, uint32_t step);
bool finder_begin_preset(const hal_air_t *air, uint8_t modes, unsigned preset);

// The radio task's steps: the frequency to tune (0: the sweep is over), then for each mode open, signal and close
uint32_t finder_frequency(void);
// Opens the next mode on this frequency. False: none left (finder_next moves on)
bool finder_open_next(void);
bool finder_signal(void);
uint16_t finder_dwell(void);	// the look's length so far allowed: dwell_ms, or hold_ms with a signal
void finder_close(int16_t rssi);
// After the last mode: the next frequency. False: the sweep is over
bool finder_next(void);

void finder_stop(void);		// ends the sweep and lets the receiver go
void finder_fail(void);
void finder_status(finder_status_t *out);
bool finder_result(unsigned index, finder_hit_t *out);
#endif
