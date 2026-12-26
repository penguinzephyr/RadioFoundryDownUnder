// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// A conventional P25 voice call (p25.h): on receive, the units of p25_rx.c become a call with its fields and its
// voice frames in order; on transmit, the units are built and released symbol by symbol. Clause numbers are
// TIA-102.BAAA-A's.

#include "p25.h"
#if CONFIG_P25_TRUNK
#include "p25_tsbk.h"
#endif

#include <string.h>

// ── Receive ──
static void call_start(p25_call_rx_t *c, const p25_rx_unit_t *u, bool late)
{
	memset(&c->call, 0, sizeof c->call);
	c->call.nac = u->nac;
	c->call.late = late;
	c->call.algid = P25_ALGID_CLEAR;
	c->call.rssi_dbm = u->rssi_dbm;
	c->active = true;
#if CONFIG_P25_ALIAS
	c->alias_part = 0;
#endif
	c->stats.calls++;
}

static void call_end(p25_call_rx_t *c)
{
	if (!c->active)
		return;
	c->active = false;
#if CONFIG_P25_ALIAS
	c->alias_part = 0;
#endif
	if (c->sink->end)
		c->sink->end(c->ctx);
}

static bool voice_lc(const p25_call_rx_t *c, uint8_t *raw, p25_lc_t *lc)
{
#if CONFIG_P25_TRUNK
	// AABH 5.2.1 uses the standard group address and source positions.
	if (c->rx.trunk && raw[0] == P25_LCF_GROUP && raw[1] == 0x90) {
		raw[1] = 0;
		p25_lc_parse(raw, lc);
		lc->mfid = 0x90;
		lc->emergency = false;
		lc->regroup_enc = (raw[2] & 0x40) != 0;
		return true;
	}
#else
	(void)c;
#endif
	return p25_lc_parse(raw, lc);
}

#if CONFIG_P25_ALIAS
// AABF-D-2 7.3.35/36: two clear ASCII parts, paired by the odd/even conveyance opcodes.
// Keep assembly inside the call: a new source, NAC, header or loss cannot inherit another caller's name.
static bool user_alias(p25_call_rx_t *c, const uint8_t *raw, uint16_t nac)
{
	if (!c->active || !c->call.have_lc || !c->call.lc.src || raw[1] != 0xA4 ||
	    raw[0] < 0x32 || raw[0] > 0x35)
		return false;
	if (!(raw[0] & 1)) {
		memcpy(c->alias_first, raw + 2, sizeof c->alias_first);
		c->alias_part = (uint8_t)(raw[0] + 1);
		c->alias_nac = nac;
		c->alias_at = c->stats.units;
		return false;
	}
	bool match = c->alias_part == raw[0] && c->alias_nac == nac &&
		c->call.nac == nac && c->stats.units - c->alias_at <= 12;
	c->alias_part = 0;
	if (!match)
		return false;
	char text[P25_ALIAS_LEN + 1];
	memcpy(text, c->alias_first, 7);
	memcpy(text + 7, raw + 2, 7);
	if (!p25_alias_text(text) || !strcmp(c->call.alias, text))
		return false;
	memcpy(c->call.alias, text, sizeof text);
	return true;
}
#endif

#if CONFIG_P25_ALIAS
static bool motorola_alias(p25_call_rx_t *c, const uint8_t *raw, uint16_t nac)
{
	p25_moto_name_t name;
	if (c->moto_nac != nac) {
		memset(&c->moto, 0, sizeof c->moto);
		c->moto_nac = nac;
	}
	if (!p25_moto_lc(&c->moto, raw, c->stats.units * 180u, &name))
		return false;
	if (!c->active || !c->call.have_lc || c->call.lc.src != name.src ||
	    c->call.lc.tgid != name.group || c->call.nac != nac ||
	    !strcmp(c->call.alias, name.text))
		return false;
	memcpy(c->call.alias, name.text, sizeof c->call.alias);
	return true;
}
#endif

static void on_unit(const p25_rx_unit_t *u, void *ctx)
{
	p25_call_rx_t *c = ctx;
	uint8_t buf[P25_HDR_BYTES];
	bool fresh = false, changed = false;
#if CONFIG_P25_ALIAS
	bool moto_term = false;
	uint8_t moto_lc[P25_LC_BYTES];
	if (c->active && u->duid == P25_DUID_TDULC && p25_tdulc_get(u->air, moto_lc) >= 0)
		moto_term = !(moto_lc[0] & 0xc0) && moto_lc[1] == 0x90 &&
			   (moto_lc[0] == 0x15 || moto_lc[0] == 0x17);
#endif

	c->stats.units++;
	if (p25_unit_sys_no_tx(u))
		c->stats.sys_no_tx++;
#if CONFIG_P25_TRUNK
	// A conventional channel on a blocked system's control channel (a trunked one's follower checks the status itself)
	if (!c->rx.trunk && p25_tsdu_sys_no_tx(u))
		c->stats.sys_no_tx++;
	if (c->sink->unit
#if CONFIG_P25_ALIAS
	    && !moto_term
#endif
	   )
		c->sink->unit(u, c->ctx);
	// A stray header or late-entry voice unit on the control channel has no grant and may have no terminator.
	if (c->control_only)
		return;
#endif
	switch (u->duid) {
	case P25_DUID_HDU:
		// A header opens a call, also on top of one whose terminator was missed
		call_end(c);
		call_start(c, u, false);
		fresh = true;
		if (p25_hdu_get(u->air, buf) >= 0) {
			c->call.have_alg = true;
			c->call.algid = buf[10];
			c->call.kid = (uint16_t)(buf[11] << 8 | buf[12]);
			c->call.lc.mfid = buf[9];
			c->call.lc.tgid = (uint16_t)(buf[13] << 8 | buf[14]);
		}
		break;
	case P25_DUID_LDU1:
	case P25_DUID_LDU2:
		if (!c->active) {
			call_start(c, u, true);
			fresh = true;
		}
		if (u->duid == P25_DUID_LDU1) {
			uint8_t raw[P25_LC_BYTES];
			p25_lc_t lc;

			if (p25_ldu_lc_get(u->air, raw) < 0) {
				c->stats.lc_fail++;
			} else if (voice_lc(c, raw, &lc)) {
#if CONFIG_P25_ALIAS
				if (!c->call.have_lc || lc.src != c->call.lc.src || u->nac != c->call.nac) {
					changed = c->call.alias[0] != 0;
					c->alias_part = 0;
					memset(c->call.alias, 0, sizeof c->call.alias);
				}
#endif
				if (!c->call.have_lc || memcmp(&lc, &c->call.lc, sizeof lc))
					changed = true;
				c->call.lc = lc;
				c->call.have_lc = true;
#if CONFIG_P25_ALIAS
			} else if (user_alias(c, raw, u->nac) || motorola_alias(c, raw, u->nac)) {
				changed = true;
#endif
			}
		} else {
			uint8_t es[P25_ES_BYTES];

			if (p25_ldu_es_get(u->air, es) < 0) {
				c->stats.es_fail++;
			} else {
				uint16_t kid = (uint16_t)(es[10] << 8 | es[11]);

				if (!c->call.have_alg || es[9] != c->call.algid || kid != c->call.kid)
					changed = true;
				c->call.have_alg = true;
				c->call.algid = es[9];
				c->call.kid = kid;
			}
		}
		break;
	case P25_DUID_TDU:
	case P25_DUID_TDULC:
#if CONFIG_P25_ALIAS
		// Motorola can carry successive alias blocks in terminators. Keep the voice channel
		// until the sequence completes or the receiver loses signal.
		if (moto_term) {
			bool updated = motorola_alias(c, moto_lc, u->nac);
			if (updated && c->sink->update)
				c->sink->update(&c->call, c->ctx);
			if (c->moto.header)
				return;
#if CONFIG_P25_TRUNK
			if (c->sink->unit)
				c->sink->unit(u, c->ctx);
#endif
		} else
		if (u->duid == P25_DUID_TDULC) {
			uint8_t raw[P25_LC_BYTES];
			if (p25_tdulc_get(u->air, raw) >= 0 &&
			    (user_alias(c, raw, u->nac) || motorola_alias(c, raw, u->nac)) && c->sink->update)
				c->sink->update(&c->call, c->ctx);
		}
#endif
		call_end(c);
		return;
	default:
		return;
	}
	if (u->rssi_dbm)
		c->call.rssi_dbm = u->rssi_dbm;
	if (fresh) {
		if (c->sink->start)
			c->sink->start(&c->call, c->ctx);
	} else if (changed && c->sink->update) {
		c->sink->update(&c->call, c->ctx);
	}
	if (u->duid == P25_DUID_HDU)
		return;
	// Encrypted voice decodes to noise: it stays here. (A late entry learns the algorithm with its first LDU2;
	// an LDU1 before that is taken as clear, as a call without encryption sync is)
#if CONFIG_P25_TRUNK
	if (c->call.have_lc && c->call.lc.regroup_enc)
		return;
#endif
	if (c->call.algid != P25_ALGID_CLEAR)
		return;
	for (uint8_t n = 0; n < P25_VOICE_FRAMES; n++) {
		uint8_t imbe[P25_IMBE_BYTES];
		int errs = p25_ldu_voice_get(u->air, n, imbe);

		c->stats.voice++;
		c->stats.voice_bits += (uint32_t)P25_VOICE_ERRS_TOTAL(errs);
		if (P25_VOICE_ERRS_BAD(errs))
			c->stats.voice_bad++;
		if (c->sink->voice)
			c->sink->voice(imbe, (uint8_t)errs, c->ctx);
	}
}

static void on_lost(void *ctx)
{
#if CONFIG_P25_ALIAS
	p25_call_rx_t *c = ctx;
	memset(&c->moto, 0, sizeof c->moto);
#endif
	call_end(ctx);
}

void p25_call_rx_init(p25_call_rx_t *c, uint16_t nac, const p25_call_sink_t *sink, void *ctx)
{
	memset(c, 0, sizeof *c);
	c->sink = sink;
	c->ctx = ctx;
	// (on_unit's context is c; the framer's is c->rx, the same address)
	p25_rx_init(&c->rx, nac, on_unit, on_lost, c);
}

// ── Transmit ──
enum { TX_HDU, TX_LDU1, TX_LDU2, TX_TERM, TX_DONE };

static void tx_unit(p25_call_tx_t *t, uint8_t state)
{
	t->state = state;
	t->sent = 0;
	t->nvoice = 0;
	if (state == TX_HDU) {
		uint8_t hdr[P25_HDR_BYTES] = { 0 };	// no message indicator: clear voice

		hdr[10] = P25_ALGID_CLEAR;
		hdr[13] = (uint8_t)(t->tgid >> 8);
		hdr[14] = (uint8_t)t->tgid;
		t->nsyms = t->ready = P25_HDU_SYMS;
		p25_unit_begin(t->unit, t->nsyms, t->nac, P25_DUID_HDU, t->ss);
		p25_hdu_put(t->unit, hdr);
	} else if (state == TX_LDU1 || state == TX_LDU2) {
		static const uint8_t lsd[2] = { 0, 0 };

		// Nothing of an LDU goes out before its first voice frame: an end that comes first sends the terminator
		// right after the LDU before (8.2.2), not an LDU of silence
		t->nsyms = P25_LDU_SYMS;
		t->ready = 0;
		p25_unit_begin(t->unit, t->nsyms, t->nac, state == TX_LDU1 ? P25_DUID_LDU1 : P25_DUID_LDU2, t->ss);
		if (state == TX_LDU1) {
			p25_ldu_lc_put(t->unit, t->lc);
		} else {
			uint8_t es[P25_ES_BYTES] = { 0 };

			es[9] = P25_ALGID_CLEAR;
			p25_ldu_es_put(t->unit, es);
		}
		p25_ldu_lsd_put(t->unit, lsd);
	} else if (state == TX_TERM) {
		t->nsyms = t->ready = P25_TDU_SYMS;
		p25_unit_begin(t->unit, t->nsyms, t->nac, P25_DUID_TDU, t->ss);
	} else {
		t->nsyms = t->ready = 0;
	}
}

void p25_call_tx_begin(p25_call_tx_t *t, uint16_t nac, const p25_lc_t *lc, uint8_t ss)
{
	memset(t, 0, sizeof *t);
	t->nac = nac;
	t->ss = ss;
	t->tgid = lc->lcf == P25_LCF_GROUP ? lc->tgid : 0;
	p25_lc_build(lc, t->lc);
	tx_unit(t, TX_HDU);
}

uint16_t p25_call_tx_ready(const p25_call_tx_t *t, uint16_t *first)
{
	*first = t->sent;
	return (uint16_t)(t->ready - t->sent);
}

void p25_call_tx_sent(p25_call_tx_t *t, uint16_t n)
{
	t->sent = (uint16_t)(t->sent + n);
	if (t->sent < t->nsyms || t->state == TX_DONE)
		return;
	switch (t->state) {
	case TX_HDU:
		tx_unit(t, t->ending ? TX_TERM : TX_LDU1);
		break;
	case TX_LDU1:
		// A terminator may follow either LDU (8.2.2)
		tx_unit(t, t->ending ? TX_TERM : TX_LDU2);
		break;
	case TX_LDU2:
		tx_unit(t, t->ending ? TX_TERM : TX_LDU1);
		break;
	default:
		tx_unit(t, TX_DONE);
		break;
	}
}

bool p25_call_tx_wants_voice(const p25_call_tx_t *t)
{
	return (t->state == TX_LDU1 || t->state == TX_LDU2) && t->nvoice < P25_VOICE_FRAMES;
}

void p25_call_tx_voice(p25_call_tx_t *t, const uint8_t imbe[P25_IMBE_BYTES])
{
	if (!p25_call_tx_wants_voice(t))
		return;
	p25_ldu_voice_put(t->unit, t->nvoice, imbe);
	t->nvoice++;
	t->ready = p25_ldu_voice_sym(t->nvoice);
}

void p25_call_tx_end(p25_call_tx_t *t, const uint8_t silence[P25_IMBE_BYTES])
{
	t->ending = true;
	// An LDU without a voice frame yet has nothing of it on air: not sent at all
	if ((t->state == TX_LDU1 || t->state == TX_LDU2) && t->nvoice == 0) {
		tx_unit(t, TX_TERM);
		return;
	}
	while (p25_call_tx_wants_voice(t))
		p25_call_tx_voice(t, silence);
}

bool p25_call_tx_done(const p25_call_tx_t *t)
{
	return t->state == TX_DONE;
}

#if CONFIG_P25_TRUNK
void p25_call_tx_single(p25_call_tx_t *t, uint16_t nsyms)
{
	// As a terminator: the unit goes out whole, then the transmission is done
	t->state = TX_TERM;
	t->ending = true;
	t->nvoice = 0;
	t->nsyms = t->ready = nsyms;
	t->sent = 0;
}
#endif
