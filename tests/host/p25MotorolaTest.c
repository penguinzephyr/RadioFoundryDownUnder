// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../../core/p25/p25_motorola.h"

// Synthetic SUID and alias TEST UNIT, with a CRC-16/GSM checksum.
static const uint8_t message[] = {
0x12, 0x34, 0x56, 0x78, 0x01, 0x02, 0x03, 0x24, 0x1f, 0x60, 0xfc, 0x79, 0xbe, 0x8d, 0x89, 0xc9, 0x23, 0x92, 0x0c, 0x16, 0xff, 0x23, 0xf5, 0xc4, 0x23, 0x4c, 0x1a};

static unsigned bit(unsigned n)
{
	return n < sizeof message * 8 ? (message[n / 8] >> (7 - n % 8)) & 1 : 0;
}

static void copy_bits(uint8_t *dst, unsigned pos, unsigned from, unsigned n)
{
	for (unsigned i = 0; i < n; i++)
		if (bit(from + i))
			dst[(pos + i) / 8] |= (uint8_t)(0x80u >> ((pos + i) % 8));
}

static void check(const p25_moto_name_t *n)
{
	assert(n->wacn == 0x12345 && n->sys == 0x678 && n->src == 0x010203);
	assert(n->group == 1234 && !strcmp(n->text, "TEST UNIT"));
}

int main(void)
{
	p25_moto_t a = { 0 };
	p25_moto_name_t name;
	uint8_t lc[9] = { 0x15, 0x90, 4, 0xd2, 5, 1, 0, 0x30, 0 };
	assert(!p25_moto_lc(&a, lc, 0, &name));
	uint8_t blocks[5][9] = {{ 0 }};
	for (unsigned i = 0; i < 5; i++) {
		blocks[i][0] = 0x17;
		blocks[i][1] = 0x90;
		blocks[i][2] = i + 1;
		blocks[i][3] = 0x30;
		copy_bits(blocks[i], 28, i * 44, 44);
	}
	assert(!p25_moto_lc(&a, blocks[4], 1, &name));
	for (unsigned i = 0; i < 3; i++)
		assert(!p25_moto_lc(&a, blocks[i], 2 + i, &name));
	assert(p25_moto_lc(&a, blocks[3], 7, &name));
	check(&name);
	memset(&a, 0, sizeof a);
	uint8_t mac[17] = { 0x91, 0x90, 17, 4, 0xd2, 2, 1, 0, 0x50 };
	copy_bits(mac, 72, 0, 64);
	assert(!p25_moto_mac(&a, mac, sizeof mac, 0, &name));
	uint8_t data[2][17] = {{ 0 }};
	for (unsigned i = 0; i < 2; i++) {
		data[i][0] = 0x95;
		data[i][1] = 0x90;
		data[i][2] = 17;
		data[i][3] = i + 1;
		data[i][4] = 0x50;
		copy_bits(data[i], 36, 64 + i * 100, 100);
	}
	assert(!p25_moto_mac(&a, data[1], 17, 1, &name));
	assert(p25_moto_mac(&a, data[0], 17, 2, &name));
	check(&name);
	// A mismatched sequence and stale fragments cannot complete a name.
	assert(!p25_moto_mac(&a, mac, sizeof mac, 10, &name));
	data[0][4] ^= 0x10;
	assert(!p25_moto_mac(&a, data[0], 17, 11, &name));
	assert(!p25_moto_mac(&a, data[1], 17, 10011, &name));
	// A validated alias can be reused for the same unit and network on a later call.
	p25_moto_cache_t cache = {0};
	assert(!p25_moto_cache_get(&cache, 1, 42));
	p25_moto_cache_put(&cache, 1, 42, "FIRST");
	assert(!strcmp(p25_moto_cache_get(&cache, 1, 42), "FIRST"));
	assert(!p25_moto_cache_get(&cache, 2, 42));
	assert(!p25_moto_cache_get(&cache, 1, 43));
	p25_moto_cache_put(&cache, 1, 42, "UPDATED");
	assert(!strcmp(p25_moto_cache_get(&cache, 1, 42), "UPDATED"));
	for (unsigned i = 0; i < P25_MOTO_CACHE_SIZE; i++)
		p25_moto_cache_put(&cache, 1, 50 + i, "NEW");
	assert(!p25_moto_cache_get(&cache, 1, 42));
	puts("p25MotorolaTest: passed");
	return 0;
}
