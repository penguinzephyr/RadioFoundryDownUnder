// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Motorola talker alias receive framing and validation.
#include "../config.h"
#if CONFIG_P25_ALIAS
#include "p25.h"
#include "p25_motorola.h"
#include <string.h>
#include "p25_motorola_lut.h"

static uint16_t crc_gsm(const uint8_t *p, unsigned n)
{
	uint16_t crc = 0;
	while (n--) {
		crc ^= (uint16_t)*p++ << 8;
		for (unsigned i = 0; i < 8; i++)
			crc = (uint16_t)((crc << 1) ^ ((crc & 0x8000) ? 0x1021 : 0));
	}
	return crc ^ 0xffffu;
}

static uint8_t inverse(uint8_t x)
{
	// Newton iteration modulo 256 for an odd operand.
	uint8_t v = x;
	for (unsigned i = 0; i < 3; i++)
		v = (uint8_t)(v * (2 - x * v));
	return v;
}

static bool decode(const uint8_t *p, unsigned n, p25_moto_name_t *out)
{
	for (unsigned chars = 1; chars <= P25_ALIAS_LEN; chars++) {
		unsigned end = 7 + 2 * chars;
		if (end + 2 > n)
			break;
		if (crc_gsm(p, end) != (uint16_t)(p[end] << 8 | p[end + 1]))
			continue;
		// Reject non-padding bits following the checksum.
		bool pad = true;
		for (unsigned k = end + 2; k < n; k++)
			if (p[k])
				pad = false;
		if (!pad)
			continue;
		uint16_t w = (uint16_t)(0xc433u + 586u * (chars - 1));
		uint8_t decoded[2 * P25_ALIAS_LEN];
		for (unsigned i = 0; i < 2 * chars; i++) {
			uint8_t enc = p[7 + i];
			decoded[i] = (uint8_t)(inverse((uint8_t)w | 1u) *
					       (uint8_t)(p25_moto_lut[enc] - (w >> 8)));
			w = (uint16_t)(w + 293u * (enc + 1u));
		}
		unsigned used = 0;
		bool ended = false;
		for (unsigned i = 0; i < chars; i++) {
			uint8_t hi = decoded[2 * i], lo = decoded[2 * i + 1];
			if (!hi && !lo) {
				ended = true;
				continue;
			}
			if (ended || hi || lo < 32 || lo > 126)
				return false;
			out->text[used++] = (char)lo;
		}
		while (used && out->text[used - 1] == ' ')
			used--;
		out->text[used] = 0;
		out->wacn = (uint32_t)p[0] << 12 | (uint32_t)p[1] << 4 | p[2] >> 4;
		out->sys = (uint16_t)((p[2] & 15) << 8 | p[3]);
		out->src = (uint32_t)p[4] << 16 | (uint32_t)p[5] << 8 | p[6];
		return used && out->src && out->src != 0xffffffu;
	}
	return false;
}

// Copy a fragment into the packed, MSB-first message. The transport may end on a half byte.
static void bits(uint8_t *dst, unsigned at, const uint8_t *src, unsigned n)
{
	for (unsigned i = 0; i < n; i++) {
		uint8_t mask = (uint8_t)(0x80u >> ((at + i) & 7));
		if (src[i >> 3] & (0x80u >> (i & 7)))
			dst[(at + i) >> 3] |= mask;
		else
			dst[(at + i) >> 3] &= (uint8_t)~mask;
	}
}

static bool fragment(p25_moto_t *a, uint8_t seq, unsigned num, const uint8_t *data,
		     unsigned offset, unsigned size, uint32_t tick, p25_moto_name_t *out)
{
	if (a->header && (uint32_t)(tick - a->at) > 10000u)
		a->header = false;
	if (!a->header || seq != a->seq ||
	    !num || num > a->count || offset + size > sizeof a->data * 8)
		return false;
	bits(a->data, offset, data, size);
	a->at = tick;
	a->mask |= (uint16_t)(1u << (num - 1));
	if (a->mask != (1u << a->count) - 1u)
		return false;
	bool ok = decode(a->data, (offset + (a->count - num + 1u) * size + 7) / 8, out);
	// The last block may arrive out of order.
	if (!ok) {
		a->header = false;
		return false;
	}
	out->group = a->group;
	a->header = false;
	return true;
}

static void header(p25_moto_t *a, uint8_t seq, uint8_t count, uint16_t group, uint32_t tick)
{
	if (!count || count > P25_MOTO_BLOCKS) {
		a->header = false;
		return;
	}
	if (!a->header || a->seq != seq || a->count != count || a->group != group ||
	    (uint32_t)(tick - a->at) > 10000u) {
		memset(a, 0, sizeof *a);
		a->header = true;
		a->seq = seq;
		a->count = count;
		a->group = group;
	}
	a->at = tick;
}

bool p25_moto_lc(p25_moto_t *a, const uint8_t lc[P25_LC_BYTES], uint32_t tick, p25_moto_name_t *out)
{
	if ((lc[0] & 0xc0) || lc[1] != 0x90)
		return false;
	unsigned op = lc[0] & 0x3f;
	if (op == 0x15) {
		header(a, lc[7] >> 4, lc[4], (uint16_t)(lc[2] << 8 | lc[3]), tick);
		return false;
	}
	if (op != 0x17)
		return false;
	uint8_t frag[6];
	frag[0] = (uint8_t)(lc[3] << 4);
	// Place the following 40 bits immediately after the leading nibble.
	for (unsigned i = 0; i < 5; i++) {
		frag[i] |= lc[i + 4] >> 4;
		frag[i + 1] = (uint8_t)(lc[i + 4] << 4);
	}
	return fragment(a, lc[3] >> 4, lc[2], frag, (lc[2] ? lc[2] - 1u : 0u) * 44u, 44, tick, out);
}

bool p25_moto_mac(p25_moto_t *a, const uint8_t *m, uint8_t len, uint32_t tick, p25_moto_name_t *out)
{
	if (len < 3 || m[1] != 0x90)
		return false;
	if (m[0] == 0x91 && len >= 17 && (m[2] & 0x3f) == len) {
		uint8_t count = m[5];
		if (count > 4) {
			a->header = false;
			return false;
		}
		header(a, m[8] >> 4, count, (uint16_t)(m[3] << 8 | m[4]), tick);
		if (a->header)
			memcpy(a->data, m + 9, 8);
		return false;
	}
	if (m[0] != 0x95 || len < 17 || (m[2] & 0x3f) != len || !m[3] || m[3] > P25_MOTO_BLOCKS)
		return false;
	uint8_t frag[13];
	frag[0] = (uint8_t)(m[4] << 4);
	for (unsigned i = 0; i < 12; i++) {
		frag[i] |= m[5 + i] >> 4;
		frag[i + 1] = (uint8_t)(m[5 + i] << 4);
	}
	return fragment(a, m[4] >> 4, m[3], frag, 64u + (m[3] - 1u) * 100u, 100, tick, out);
}

static unsigned cache_index(const p25_moto_cache_t *cache, uint32_t network, uint32_t src)
{
	for (unsigned i = 0; i < P25_MOTO_CACHE_SIZE; i++)
		if (cache->entries[i].src == src && cache->entries[i].network == network)
			return i;
	return P25_MOTO_CACHE_SIZE;
}

const char *p25_moto_cache_get(const p25_moto_cache_t *cache, uint32_t network, uint32_t src)
{
	if (!network || !src)
		return NULL;
	unsigned i = cache_index(cache, network, src);
	return i < P25_MOTO_CACHE_SIZE ? cache->entries[i].text : NULL;
}

void p25_moto_cache_put(p25_moto_cache_t *cache, uint32_t network, uint32_t src, const char *text)
{
	if (!network || !src || !text[0])
		return;
	unsigned i = cache_index(cache, network, src);
	if (i == P25_MOTO_CACHE_SIZE) {
		i = cache->next;
		cache->next = (cache->next + 1u) % P25_MOTO_CACHE_SIZE;
	}
	cache->entries[i].network = network;
	cache->entries[i].src = src;
	strncpy(cache->entries[i].text, text, P25_ALIAS_LEN);
	cache->entries[i].text[P25_ALIAS_LEN] = 0;
}
#endif
