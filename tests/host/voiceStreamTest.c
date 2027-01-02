// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2027 Rodney Grech
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "radio/voice_stream.h"

static unsigned checks;
#define CHECK(x) do { assert(x); checks++; } while (0)
static uint32_t u32(const uint8_t *p) { return p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }

int main(void)
{
	uint8_t frame[11], out[1024];
	memset(frame, 0x55, sizeof(frame));
	voice_stream_begin();
	voice_stream_frame(VOICE_STREAM_IMBE, frame, 3);
	CHECK(voice_stream_read(out, sizeof(out)) == 5 && out[4] == 0);
	voice_stream_enable(true);
	voice_stream_frame(0, frame, 0);
	voice_stream_frame(VOICE_STREAM_IMBE, NULL, 0);
	CHECK(voice_stream_read(out, sizeof(out)) == 5);
	voice_stream_frame(VOICE_STREAM_IMBE, frame, 3);
	CHECK(voice_stream_read(out, 4) == 0);
	CHECK(voice_stream_read(out, 23) == 5);
	CHECK(voice_stream_read(out, 24) == 24 && out[4] == 1);
	CHECK(u32(out + 5) == 0 && out[9] == 1 && out[11] == VOICE_STREAM_IMBE && out[12] == 3);
	CHECK(memcmp(out + 13, frame, 11) == 0);
	voice_stream_begin();
	voice_stream_frame(VOICE_STREAM_AMBE_FEC, frame, 0xff);
	CHECK(voice_stream_read(out, sizeof(out)) == 24);
	CHECK(out[9] == 2 && out[11] == VOICE_STREAM_AMBE_FEC && out[12] == 0xff);
	CHECK(out[22] == 0 && out[23] == 0);
	for (unsigned i = 0; i < VOICE_STREAM_DEPTH + 3; i++) voice_stream_frame(VOICE_STREAM_IMBE, frame, 0);
	CHECK(voice_stream_read(out, 5 + 32 * VOICE_STREAM_RECORD) == 5 + 32 * VOICE_STREAM_RECORD);
	CHECK(u32(out) == 3 && out[4] == 32 && u32(out + 5) == 2);
	CHECK(voice_stream_read(out, sizeof(out)) == 5 + 32 * VOICE_STREAM_RECORD);
	voice_stream_frame(VOICE_STREAM_IMBE, frame, 0);
	CHECK(voice_stream_read(out, sizeof(out)) == 24 && u32(out + 5) == 69);
	voice_stream_frame(VOICE_STREAM_IMBE, frame, 0);
	voice_stream_enable(false);
	voice_stream_frame(VOICE_STREAM_IMBE, frame, 0);
	CHECK(voice_stream_read(out, sizeof(out)) == 5);
	voice_stream_enable(true);
	for (unsigned j = 0; j < 1000; j++) {
		voice_stream_frame(VOICE_STREAM_AMBE_FEC, frame, 0);
		CHECK(voice_stream_read(out, sizeof(out)) == 24 && out[4] == 1);
	}
	printf("voiceStreamTest: %u checks passed\n", checks);
	return 0;
}
