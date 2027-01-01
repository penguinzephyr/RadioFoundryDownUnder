// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
#include "pager.h"
#include <string.h>

static pager_view_t view = { .status = { .hz = PAGER_DEFAULT_HZ, .baud = PAGER_DEFAULT_BAUD } };
static pocsag_t decoder;
static const hal_baseband_t *source;
static uint16_t next_id;
static uint32_t expected_us;
static bool timed, arrived;
#if CONFIG_PAGER_STORE
static uint32_t revision;
#define PAGER_INBOX_CHANGED() (++revision)
#else
#define PAGER_INBOX_CHANGED() ((void)0)
#endif

static void ready(void *ctx, const pocsag_page_t *page)
{
	(void)ctx;
	// Keep the newest ten receptions, even if the oldest page is still unread.
	unsigned index = view.status.count;
	if (index == PAGER_INBOX) {
		if (view.messages[0].unread) {
			--view.status.unread;
			++view.status.unread_replaced;
		}
		for (unsigned i = 0; i + 1 < view.status.count; ++i)
			view.messages[i] = view.messages[i + 1];
		index = view.status.count - 1;
	} else {
		++view.status.count;
	}
	// The screen holds a 16-bit identifier. Skip zero and any still-held ID on wrap.
	bool collision;
	do {
		if (++next_id == 0) ++next_id;
		collision = false;
		for (unsigned i = 0; i < view.status.count; ++i)
			if (view.messages[i].id == next_id) collision = true;
	} while (collision);
	view.messages[index] = (pager_message_t){ .page = *page, .id = next_id, .unread = true };
	view.status.last_id = next_id;
	++view.status.unread;
	arrived = true;
	PAGER_INBOX_CHANGED();
}

bool pager_start(const hal_baseband_t *tap, uint32_t hz, uint32_t baud)
{
	if (view.status.active || !tap || !tap->rx_start || !tap->rx_read || !tap->rx_stop || tap->rx_channels != 1 ||
	    !pocsag_init(&decoder, tap->rx_rate_hz, baud, ready, NULL) || !tap->rx_start()) {
		view.status.failed = true;
		return false;
	}
	source = tap;
	view.status.active = true;
	view.status.failed = false;
	view.status.hz = hz;
	view.status.baud = baud;
	view.status.stats = decoder.stats;
	view.status.gaps = 0;
	timed = false;
	return true;
}

void pager_stop(void)
{
	if (view.status.active) {
		source->rx_stop();
		pocsag_gap(&decoder);
		view.status.stats = decoder.stats;
		view.status.active = false;
	}
}
void pager_fail(void) { view.status.failed = true; }

#if CONFIG_PAGER_TRIGGER
void pager_allow_empty(const uint32_t *rics)
{
	if (rics) memcpy(decoder.empty_ric_plus_one, rics, sizeof decoder.empty_ric_plus_one);
	else memset(decoder.empty_ric_plus_one, 0, sizeof decoder.empty_ric_plus_one);
}
#endif

bool pager_poll(void)
{
	if (!view.status.active)
		return false;
	arrived = false;
	// Bound work per tick while draining more than one receive half if necessary.
	int16_t buf[64];
	for (unsigned chunk = 0; chunk < 8; ++chunk) {
		uint32_t start = source->rx_time_us ? source->rx_time_us() : 0;
		uint16_t n = source->rx_read(buf, sizeof buf / sizeof buf[0]);
		if (!n)
			break;
		if (source->rx_time_us) {
			int32_t delta = (int32_t)(start - expected_us);
			if (timed && (delta > 2000 || delta < -2000)) {
				++view.status.gaps;
				pocsag_gap(&decoder);
			}
			expected_us = start + (uint32_t)n * 1000000u / source->rx_rate_hz;
			timed = true;
		}
		for (unsigned i = 0; i < n; ++i)
			pocsag_sample(&decoder, buf[i]);
	}
	view.status.stats = decoder.stats;
	return arrived;
}

void pager_delete_all(void)
{
	if (view.status.count)
		PAGER_INBOX_CHANGED();
	memset(view.messages, 0, sizeof view.messages);
	view.status.count = 0;
	view.status.unread = 0;
}

void pager_ack(uint16_t id)
{
	for (unsigned i = 0; i < view.status.count; ++i)
		if ((id == 0 || view.messages[i].id == id) && view.messages[i].unread) {
			PAGER_INBOX_CHANGED();
			view.messages[i].unread = false;
			--view.status.unread;
		}
}
const pager_view_t *pager_view(void) { return &view; }

#if CONFIG_PAGER_STORE
uint32_t pager_revision(void) { return revision; }

// A versioned caller owns the header and CRC. Keep the body independent of C struct padding.
void pager_snapshot(uint8_t out[PAGER_SNAPSHOT_BYTES])
{
	memset(out, 0, PAGER_SNAPSHOT_BYTES);
	out[0] = view.status.count;
	for (unsigned i = 0; i < out[0]; i++) {
		const pager_message_t *m = &view.messages[i];
		uint8_t *p = out + 1u + i * PAGER_SNAPSHOT_ROW;
		p[0] = (uint8_t)m->id;
		p[1] = (uint8_t)(m->id >> 8);
		p[2] = (uint8_t)m->page.ric;
		p[3] = (uint8_t)(m->page.ric >> 8);
		p[4] = (uint8_t)(m->page.ric >> 16);
		p[5] = m->page.function | (m->unread ? 4u : 0u) | (m->page.truncated ? 8u : 0u);
		memcpy(p + 6, m->page.text, strlen(m->page.text));
	}
}

bool pager_snapshot_restore(const uint8_t in[PAGER_SNAPSHOT_BYTES])
{
	if (view.status.active || in[0] > PAGER_INBOX)
		return false;
	for (unsigned i = 0; i < in[0]; i++) {
		const uint8_t *p = in + 1u + i * PAGER_SNAPSHOT_ROW;
		if ((!p[0] && !p[1]) || (p[4] & 0xe0u) || (p[5] & 0xf0u) ||
		    !memchr(p + 6, 0, POCSAG_TEXT_MAX + 1u))
			return false;
		for (unsigned j = 0; j < i; j++) {
			const uint8_t *prior = in + 1u + j * PAGER_SNAPSHOT_ROW;
			if (prior[0] == p[0] && prior[1] == p[1])
				return false;
		}
	}

	memset(view.messages, 0, sizeof view.messages);
	view.status.count = in[0];
	view.status.unread = 0;
	next_id = 0;
	for (unsigned i = 0; i < in[0]; i++) {
		const uint8_t *p = in + 1u + i * PAGER_SNAPSHOT_ROW;
		pager_message_t *m = &view.messages[i];
		m->id = (uint16_t)(p[0] | p[1] << 8);
		m->page.ric = p[2] | (uint32_t)p[3] << 8 | (uint32_t)p[4] << 16;
		m->page.function = p[5] & 3u;
		m->unread = (p[5] & 4u) != 0;
		m->page.truncated = (p[5] & 8u) != 0;
		memcpy(m->page.text, p + 6, sizeof m->page.text);
		view.status.unread += m->unread;
		next_id = m->id;
	}
	view.status.last_id = next_id;
	return true;
}
#endif
