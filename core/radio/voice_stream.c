// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2027 Rodney Grech
#include "radio/voice_stream.h"
#if CONFIG_VOICE_STREAM
#include <string.h>

#define LOAD(v) __atomic_load_n(&(v), __ATOMIC_ACQUIRE)
#define STORE(v, x) __atomic_store_n(&(v), (x), __ATOMIC_RELEASE)
static uint8_t ring[VOICE_STREAM_DEPTH][VOICE_STREAM_RECORD];
static uint32_t head, tail, sequence, dropped;
static uint16_t call;
static bool enabled;

static void put32(uint8_t *p, uint32_t n)
{
	for (unsigned i = 0; i < 4; i++) p[i] = (uint8_t)(n >> (8 * i));
}

void voice_stream_begin(void) { call++; }

void voice_stream_enable(bool on)
{
	if (!on) STORE(enabled, false);
	STORE(tail, LOAD(head));
	if (on) STORE(enabled, true);
}

void voice_stream_frame(uint8_t format, const uint8_t *frame, uint8_t errors)
{
	if (!LOAD(enabled) || frame == NULL || (format != VOICE_STREAM_IMBE && format != VOICE_STREAM_AMBE_FEC))
		return;
	uint32_t seq = sequence++, h = head;
	if (h - LOAD(tail) >= VOICE_STREAM_DEPTH) {
		STORE(dropped, dropped + 1);
		return;
	}
	uint8_t *p = ring[h & (VOICE_STREAM_DEPTH - 1u)];
	put32(p, seq);
	p[4] = (uint8_t)call;
	p[5] = (uint8_t)(call >> 8);
	p[6] = format;
	p[7] = errors;
	memset(p + 8, 0, 11);
	memcpy(p + 8, frame, format == VOICE_STREAM_IMBE ? 11 : 9);
	STORE(head, h + 1);
}

size_t voice_stream_read(uint8_t *out, size_t cap)
{
	if (cap < 5) return 0;
	put32(out, LOAD(dropped));
	uint32_t t = tail, h = LOAD(head);
	size_t count = (cap - 5) / VOICE_STREAM_RECORD;
	if (count > h - t) count = h - t;
	if (count > 255) count = 255;
	out[4] = (uint8_t)count;
	for (size_t i = 0; i < count; i++)
		memcpy(out + 5 + i * VOICE_STREAM_RECORD, ring[(t + i) & (VOICE_STREAM_DEPTH - 1u)], VOICE_STREAM_RECORD);
	STORE(tail, t + (uint32_t)count);
	return 5 + count * VOICE_STREAM_RECORD;
}
#endif
