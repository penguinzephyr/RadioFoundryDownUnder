// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// The sweep (docs/spec/signal-finder.md 2). The radio task calls these in turn and holds its lock around them, so the
// UI's reads (finder_status, finder_result) see a whole step
#include "config.h"
#if CONFIG_SIGNAL_FINDER
#include "finder.h"
#include "finder_presets.h"
#include <string.h>

static finder_status_t status;
static finder_hit_t hits[FINDER_MAX];
static const hal_air_t *air;
static bool looking, signal_seen;
static uint8_t next_mode;	// the mode finder_open_next tries next on this frequency

uint8_t finder_receivable(const hal_air_t *a, uint8_t modes)
{
	uint8_t out = 0;
	for (uint8_t m = 0; m < FINDER_MODES; m++) {
		const finder_mode_t *f = finder_modes[m];
		if ((modes & FINDER_BIT(m)) && f && (!f->can || f->can(a)))
			out |= (uint8_t)FINDER_BIT(m);
	}
	return out;
}

static bool begin(const hal_air_t *a, uint8_t modes)
{
	if (status.held)
		return false;
	uint8_t can = finder_receivable(a, modes);
	if (!can)
		return false;
	air = a;
	memset(hits, 0, sizeof hits);
	status = (finder_status_t){ .modes = can, .asked = modes, .mode = FINDER_MODES, .preset = -1, .held = true, .scanning = true };
	looking = false;
	next_mode = 0;
	return true;
}

bool finder_begin(const hal_air_t *a, uint8_t modes, uint32_t start, uint32_t end, uint32_t step)
{
	if (!start || end < start || step < FINDER_STEP_MIN || (end - start) % step || !begin(a, modes))
		return false;
	status.start = status.hz = start;
	status.end = end;
	status.step = step;
	status.total = (end - start) / step + 1u;
	return true;
}

bool finder_begin_preset(const hal_air_t *a, uint8_t modes, unsigned preset)
{
	if (preset >= FINDER_PRESETS || !finder_presets[preset].count || !begin(a, modes))
		return false;
	const finder_preset_t *p = &finder_presets[preset];
	status.preset = (int8_t)preset;
	status.start = status.hz = p->hz[0];
	status.end = p->hz[p->count - 1u];
	status.total = p->count;
	return true;
}

uint32_t finder_frequency(void) { return status.scanning ? status.hz : 0; }

bool finder_open_next(void)
{
	while (next_mode < FINDER_MODES) {
		uint8_t m = next_mode++;
		const finder_mode_t *f = finder_modes[m];
		if (!(status.modes & FINDER_BIT(m)) || !f)
			continue;
		if (!f->open(air, status.hz))
			continue;	// this mode can't look here (out of its band): the next one
		status.mode = m;
		looking = true;
		signal_seen = false;
		return true;
	}
	status.mode = FINDER_MODES;
	return false;
}

bool finder_signal(void)
{
	if (!looking)
		return false;
	const finder_mode_t *f = finder_modes[status.mode];
	if (!signal_seen && f->signal && f->signal())
		signal_seen = true;
	return signal_seen;
}

uint16_t finder_dwell(void)
{
	if (!looking)
		return 0;
	const finder_mode_t *f = finder_modes[status.mode];
	return finder_signal() ? f->hold_ms : f->dwell_ms;
}

// One hit per frequency, mode and identity: the same again counts, and keeps the stronger RSSI
static bool same(const finder_hit_t *a, const finder_hit_t *b)
{
	if (a->hz != b->hz || a->mode != b->mode)
		return false;
	switch (a->mode) {
	case FINDER_P25:
		return a->id.p25.nac == b->id.p25.nac && a->id.p25.wacn == b->id.p25.wacn && a->id.p25.sysid == b->id.p25.sysid &&
		       a->id.p25.rfss == b->id.p25.rfss && a->id.p25.site == b->id.p25.site;
	case FINDER_NXDN: return a->id.nxdn.ran == b->id.nxdn.ran;
	case FINDER_YSF: return a->id.ysf.dgid == b->id.ysf.dgid;
	case FINDER_DMR: return a->id.dmr.cc == b->id.dmr.cc;
	default: return true;
	}
}

static void record(const finder_hit_t *h)
{
	for (unsigned i = 0; i < status.count; i++) {
		if (!same(&hits[i], h))
			continue;
		finder_hit_t keep = *h;
		keep.seen = hits[i].seen < UINT8_MAX ? (uint8_t)(hits[i].seen + 1u) : UINT8_MAX;
		if (hits[i].rssi && (!keep.rssi || hits[i].rssi > keep.rssi))
			keep.rssi = hits[i].rssi;
		hits[i] = keep;
		return;
	}
	if (status.count >= FINDER_MAX) {
		if (status.dropped != UINT16_MAX)
			status.dropped++;
		return;
	}
	hits[status.count] = *h;
	hits[status.count].seen = 1;
	status.count++;
}

// A digital mode already named this frequency in this pass: FM doesn't list the same carrier again
static bool named_here(uint32_t hz)
{
	for (unsigned i = 0; i < status.count; i++)
		if (hits[i].hz == hz && hits[i].mode != FINDER_FM)
			return true;
	return false;
}

void finder_close(int16_t rssi)
{
	if (!looking)
		return;
	looking = false;
	const finder_mode_t *f = finder_modes[status.mode];
	finder_hit_t h;
	memset(&h, 0, sizeof h);
	h.hz = status.hz;
	h.mode = status.mode;
	h.rssi = rssi;
	if (f->close(rssi, &h) && !(status.mode == FINDER_FM && named_here(status.hz))) {
		h.hz = status.hz;
		h.mode = status.mode;
		if (!h.rssi)
			h.rssi = rssi;
		record(&h);
	}
}

bool finder_next(void)
{
	if (looking)
		finder_close(0);
	status.checked++;
	next_mode = 0;
	status.mode = FINDER_MODES;
	if (status.checked >= status.total) {
		status.scanning = false;
		return false;
	}
	if (status.preset >= 0)
		status.hz = finder_presets[status.preset].hz[status.checked];
	else
		status.hz += status.step;
	return true;
}

// Ends the look without listing what it saw: a stop or a failure isn't a finished look
static void abandon(void)
{
	if (!looking)
		return;
	looking = false;
	finder_hit_t ignored;
	(void)finder_modes[status.mode]->close(0, &ignored);
}

void finder_stop(void)
{
	abandon();
	status.scanning = status.held = false;
	status.mode = FINDER_MODES;
}

void finder_fail(void)
{
	abandon();
	status.failed = true;
	status.scanning = false;
}

void finder_status(finder_status_t *out) { *out = status; }

bool finder_result(unsigned index, finder_hit_t *out)
{
	if (index >= status.count)
		return false;
	*out = hits[index];
	return true;
}
#endif
