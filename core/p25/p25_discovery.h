// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
#ifndef RFOUNDRY_P25_DISCOVERY_H
#define RFOUNDRY_P25_DISCOVERY_H
#include "p25_tsbk.h"
#include "hal_air.h"

#define P25_DISCOVERY_START 400000000u
#define P25_DISCOVERY_END 430000000u
#define P25_DISCOVERY_STEP 6250u
#define P25_DISCOVERY_MAX 64u
#define P25_DISCOVERY_DETAILS 128u

typedef struct {
	uint32_t hz, wacn, advertised_hz;
	uint16_t nac, sysid, channel;
	uint8_t rfss, site, lra, ssc;
	int16_t rssi;
	uint16_t valid, invalid;
} p25_discovery_site_t;

typedef struct {
	uint8_t owner, kind; // IDEN, ADJ, SCCB
	union {
		p25_iden_air_t plan;
		struct { uint16_t sysid, ch; uint8_t rfss, site, lra, ssc; } neighbor;
		struct { uint16_t ch[2]; uint8_t rfss, site; } secondary;
	} u;
} p25_discovery_detail_t;

typedef struct {
	uint32_t start, end, hz, checked, total;
	uint16_t partial, dropped;
	uint8_t count;
	bool held, scanning, failed;
} p25_discovery_status_t;

#if CONFIG_P25_EVENTS
#define P25_EVENTS_DEPTH 12u
#define P25_EVENTS_STOP UINT32_MAX
#define P25_EVENTS_SINGLE_FREQUENCY 0u // discovery request end value for continuous receive
enum {
	P25_EVENT_GROUP, P25_EVENT_UNIT, P25_EVENT_AFF, P25_EVENT_REG,
	P25_EVENT_QUEUED, P25_EVENT_DENIED, P25_EVENT_DEREG, P25_EVENT_SITE, P25_EVENT_NEIGHBOR,
};
typedef struct {
	uint32_t ms, src, dst, hz;
	uint16_t channel, tg;
	uint8_t kind, code, slot;
} p25_event_t;

typedef struct {
	uint32_t hz, wacn, last_ms;
	uint16_t sysid, nac, rate;
	uint8_t rfss, site, count;
	int16_t rssi;
	bool active, failed, locked, identity;
} p25_events_status_t;

bool p25_events_begin(const hal_air_t *air, uint32_t hz);
bool p25_events_active(void);
void p25_events_tick(uint32_t now);
void p25_events_status(p25_events_status_t *out);
bool p25_events_row(unsigned i, p25_event_t *out);
#endif

// Radio task owns these operations. Provider callbacks only modify the private candidate.
bool p25_discovery_begin(const hal_air_t *air, uint32_t start, uint32_t end);
bool p25_discovery_begin_nsw(const hal_air_t *air);
bool p25_discovery_begin_vic(const hal_air_t *air);
bool p25_discovery_open(void);
bool p25_discovery_signal(void);
void p25_discovery_finish_frequency(int16_t rssi);
void p25_discovery_cancel(void);
void p25_discovery_stop(void);
void p25_discovery_fail(void);
void p25_discovery_status(p25_discovery_status_t *out);
bool p25_discovery_result(unsigned index, p25_discovery_site_t *out);
bool p25_discovery_detail(unsigned site, unsigned index, p25_discovery_detail_t *out);
#endif
