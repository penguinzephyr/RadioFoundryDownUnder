// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
#include "config.h"
#if CONFIG_P25_DISCOVERY
#include "p25_discovery.h"
#include "air/air_session.h"
#include <string.h>

// NSW control frequencies in Hz, deduplicated from the supplied list below 430 MHz.
static const uint32_t nsw_control_hz[] = {
	413112500u, 413187500u, 415050000u, 415112500u, 415387500u, 416075000u,
	416100000u, 416112500u, 416125000u, 416137500u, 416162500u, 416175000u,
	416187500u, 416250000u, 416262500u, 416287500u, 416300000u, 416312500u,
	416337500u, 416412500u, 416462500u, 416475000u, 416487500u, 416512500u,
	416525000u, 416537500u, 416700000u, 416812500u, 416875000u, 416887500u,
	416925000u, 416950000u, 417262500u, 417337500u, 417450000u, 417475000u,
	417512500u, 418525000u, 418650000u, 418675000u, 418825000u, 418925000u,
	419000000u, 419012500u, 419025000u, 419037500u, 419050000u, 419062500u,
	419075000u, 419087500u, 419100000u, 419112500u, 419125000u, 419137500u,
	419150000u, 419162500u, 419175000u, 419187500u, 419200000u, 419212500u,
	419225000u, 419237500u, 419350000u, 419400000u, 419437500u, 419475000u,
	419500000u, 419512500u, 419525000u, 419537500u, 419550000u, 419562500u,
	419575000u, 419587500u, 419600000u, 419612500u, 419625000u, 419637500u,
	419650000u, 419662500u, 419675000u, 419687500u, 419700000u, 419712500u,
	419725000u, 419737500u, 419775000u, 419912500u, 420275000u, 420287500u,
	420300000u, 420312500u, 420325000u, 420337500u, 420350000u, 420362500u,
	420375000u, 420387500u, 420400000u, 420412500u, 420425000u, 420437500u,
	420462500u, 420475000u, 420487500u, 420500000u, 421512500u, 421525000u,
	421625000u, 421675000u, 422250000u, 422262500u, 422275000u, 422287500u,
	422300000u, 422312500u, 422325000u, 422337500u, 422350000u, 422375000u,
	422387500u, 422400000u, 422412500u, 422425000u, 422437500u, 422450000u,
	422462500u, 422475000u, 422500000u, 423512500u, 423562500u, 423575000u,
	423587500u, 423600000u, 423625000u, 423687500u, 423700000u,
};
#define NSW_CONTROL_COUNT (sizeof nsw_control_hz / sizeof nsw_control_hz[0])
_Static_assert(NSW_CONTROL_COUNT == 137, "NSW preset channel count");

// VIC Preset frequencies, including entries outside the 12.5 kHz grid.
static const uint32_t vic_control_hz[] = {
	165375000u, 165412500u, 165487500u, 165625000u, 165712500u, 165725000u,
	165912500u, 165925000u, 165950000u, 165970000u, 165975000u, 166112500u,
	166125000u, 166187500u, 166200000u, 166225000u, 166250000u, 166262500u,
	166275000u, 166300000u, 166312500u, 166325000u, 166337500u, 166350000u,
	166362500u, 166375000u, 166387500u, 166400000u, 166412500u, 166425000u,
	166437500u, 166450000u, 166462500u, 166475000u, 166487500u, 166500000u,
	166512500u, 166525000u, 166537500u, 166550000u, 166562000u, 166562500u,
	166575000u, 166587500u, 166600000u, 166612500u, 166625000u, 166637500u,
	166650000u, 166662500u, 166675000u, 166687500u, 167600000u, 167612500u,
	167625000u, 167637500u, 167662500u, 167750000u, 167762500u, 167800000u,
	167812500u, 167825000u, 167837500u, 167850000u, 167862500u, 167875000u,
	167900000u, 167912500u, 167925000u, 167937500u, 167950000u, 167962500u,
	167975000u, 167987500u, 168000000u, 168012500u, 168050000u, 168062500u,
	168075000u, 168087500u, 168100000u, 168112500u, 168125000u, 168137500u,
	168150000u, 168162500u, 168175000u, 168187500u,
};
#define VIC_CONTROL_COUNT (sizeof vic_control_hz / sizeof vic_control_hz[0])
_Static_assert(VIC_CONTROL_COUNT == 88, "VIC preset channel count");

static const uint32_t *preset_hz;
static p25_discovery_status_t status;
static p25_discovery_site_t sites[P25_DISCOVERY_MAX];
static p25_discovery_detail_t details[P25_DISCOVERY_DETAILS];
static unsigned used;
static struct {
	p25_discovery_site_t site;
	p25_discovery_detail_t detail[32];
	unsigned n, dropped;
	bool net, rfss, nac, conflict;
} candidate;
static air_session_t session;
static p25_rx_t rx;
static uint8_t frame[P25_UNIT_BYTES_MAX];
static const hal_air_t *provider;
static hal_air_t receive_only;
static bool signal;

static uint32_t fit_rx(const air_profile_t *p)
{
	return provider->fit(p) & ~((uint32_t)AIR_FIT_TX);
}

static bool same_detail(const p25_discovery_detail_t *a, const p25_discovery_detail_t *b)
{
	if (a->kind != b->kind) return false;
	if (a->kind == P25_TSBK_IDEN) return a->u.plan.id == b->u.plan.id;
	if (a->kind == P25_TSBK_ADJ)
		return a->u.neighbor.sysid == b->u.neighbor.sysid && a->u.neighbor.rfss == b->u.neighbor.rfss &&
		       a->u.neighbor.site == b->u.neighbor.site;
	return a->u.secondary.rfss == b->u.secondary.rfss && a->u.secondary.site == b->u.secondary.site &&
	       a->u.secondary.ch[0] == b->u.secondary.ch[0] && a->u.secondary.ch[1] == b->u.secondary.ch[1];
}

static void add_detail(p25_discovery_detail_t d)
{
	for (unsigned i = 0; i < candidate.n; ++i)
		if (same_detail(&candidate.detail[i], &d)) { candidate.detail[i] = d; return; }
	if (candidate.n < sizeof candidate.detail / sizeof candidate.detail[0])
		candidate.detail[candidate.n++] = d;
	else ++candidate.dropped;
}

#if CONFIG_P25_EVENTS
static bool events_mode;
static uint32_t events_ms, rate_at, rate_blocks;
static uint16_t events_rate;
static struct {
	p25_event_t row[P25_EVENTS_DEPTH];
	uint32_t total, blocks, last_ms, wacn;
	uint16_t sysid, nac;
	int16_t rssi;
	uint8_t rfss, site;
	bool net, identity;
} events;
static unsigned events_seq;

// The radio task resets the journal with the receive session closed; the provider is its only writer while open.
static void events_bump_seq(void)
{
	unsigned seq = __atomic_load_n(&events_seq, __ATOMIC_RELAXED);
	__atomic_store_n(&events_seq, seq + 1u, __ATOMIC_SEQ_CST);
}

static void event_add(p25_event_t e)
{
	unsigned count = events.total < P25_EVENTS_DEPTH ? events.total : P25_EVENTS_DEPTH;
	for (unsigned i = 0; i < count; i++) {
		p25_event_t *old = &events.row[(events.total - 1u - i) % P25_EVENTS_DEPTH];
		bool voice = e.kind == P25_EVENT_GROUP || e.kind == P25_EVENT_UNIT;
		bool update = voice && (!e.src || !old->src);
		if (old->kind == e.kind && (old->src == e.src || update) && old->dst == e.dst && old->tg == e.tg &&
		    old->channel == e.channel && (old->code == e.code || update) && e.ms - old->ms < 2000u) {
			old->ms = e.ms;
			if (e.src) { old->src = e.src; old->code = e.code; }
			if (e.hz) { old->hz = e.hz; old->slot = e.slot; }
			return;
		}
	}
	events.row[events.total++ % P25_EVENTS_DEPTH] = e;
}

static void event_channel(p25_event_t *e)
{
	e->slot = UINT8_MAX;
	for (unsigned i = 0; i < candidate.n; i++) {
		const p25_discovery_detail_t *d = &candidate.detail[i];
		const p25_iden_air_t *p = &d->u.plan;
		if (d->kind != P25_TSBK_IDEN || p->id != e->channel >> 12 || !p->slots ||
		    p->base > UINT32_MAX / 5u || p->spacing > UINT16_MAX / 25u)
			continue;
		e->hz = p25_chan_hz(e->channel, p->base * 5u, (uint16_t)(p->spacing * 25u), p->slots);
		if (p->slots > 1)
			e->slot = (e->channel & 0xfffu) % p->slots;
		break;
	}
}

static void events_block(const p25_tsbk_t *m, const p25_rx_unit_t *u, bool parsed)
{
	p25_event_t e = { .ms = __atomic_load_n(&events_ms, __ATOMIC_RELAXED), .slot = UINT8_MAX };
	events_bump_seq();
	if (events.blocks && events.nac != u->nac && e.ms - events.last_ms < 1500u)
		goto done;
	if (!events.blocks || events.nac != u->nac) {
		events.identity = events.net = false;
		candidate.n = 0;
	}
	events.nac = u->nac;
	events.last_ms = e.ms;
	events.rssi = u->rssi_dbm;
	events.blocks++;
	if (!parsed) {
		// TIA-102.AABC-D Table 7-1 names this outbound opcode; do not infer a unit ID.
		if (m->mfid == 0 && m->opcode == P25_OP_U_DE_REG_ACK) {
			e.kind = P25_EVENT_DEREG;
			event_add(e);
		}
		goto done;
	}
	switch (m->kind) {
	case P25_TSBK_GRANT: {
		const p25_grant_t *g = &m->u.grant;
		e.kind = g->unit ? P25_EVENT_UNIT : P25_EVENT_GROUP;
		e.src = g->src;
		e.dst = g->dst;
		e.tg = g->tg;
		e.channel = g->ch;
		e.code = g->has_svc ? g->svc : 0;
		event_channel(&e);
		event_add(e);
		if (g->ch2 && g->tg2) {
			e.src = 0;
			e.channel = g->ch2;
			e.tg = g->tg2;
			e.hz = 0;
			event_channel(&e);
			event_add(e);
		}
		break;
	}
	case P25_TSBK_AFF_RSP:
		e.kind = P25_EVENT_AFF;
		e.src = m->u.aff.dst;
		e.tg = m->u.aff.tg;
		e.code = m->u.aff.gav;
		event_add(e);
		break;
	case P25_TSBK_REG_RSP:
		e.kind = P25_EVENT_REG;
		e.src = m->u.reg.id;
		e.code = m->u.reg.rv;
		event_add(e);
		break;
	case P25_TSBK_QUEUED:
	case P25_TSBK_DENY:
		e.kind = m->kind == P25_TSBK_QUEUED ? P25_EVENT_QUEUED : P25_EVENT_DENIED;
		e.src = m->u.rsp.dst;
		e.dst = m->u.rsp.svc;
		e.code = m->u.rsp.reason;
		event_add(e);
		break;
	case P25_TSBK_IDEN:
		add_detail((p25_discovery_detail_t){ .kind = m->kind, .u.plan = m->u.iden });
		break;
	case P25_TSBK_NET:
		events.wacn = m->u.net.wacn;
		events.net = true;
		break;
	case P25_TSBK_RFSS:
		if (!events.identity || events.rfss != m->u.site.rfss || events.site != m->u.site.site ||
		    events.sysid != m->u.site.sysid) {
			events.sysid = m->u.site.sysid;
			events.rfss = m->u.site.rfss;
			events.site = m->u.site.site;
			events.identity = true;
			e.kind = P25_EVENT_SITE;
			e.src = events.rfss;
			e.dst = events.site;
			event_add(e);
		}
		break;
	case P25_TSBK_ADJ: {
		p25_discovery_detail_t d = { .kind = m->kind, .u.neighbor = {
			m->u.site.sysid, m->u.site.ch, m->u.site.rfss, m->u.site.site, m->u.site.lra, m->u.site.ssc } };
		for (unsigned i = 0; i < candidate.n; i++)
			if (same_detail(&candidate.detail[i], &d))
				goto done;
		add_detail(d);
		e.kind = P25_EVENT_NEIGHBOR;
		e.src = m->u.site.rfss;
		e.dst = m->u.site.site;
		e.channel = m->u.site.ch;
		event_channel(&e);
		event_add(e);
		break;
	}
	default:
		break;
	}
done:
	events_bump_seq();
}

bool p25_events_begin(const hal_air_t *air, uint32_t hz)
{
	if (!p25_discovery_begin(air, hz, hz))
		return false;
	events_bump_seq();
	memset(&events, 0, sizeof events);
	events_bump_seq();
	rate_blocks = rate_at = events_rate = 0;
	events_mode = true;
	return true;
}

bool p25_events_active(void) { return events_mode; }

void p25_events_tick(uint32_t now)
{
	__atomic_store_n(&events_ms, now, __ATOMIC_RELAXED);
	unsigned seq = __atomic_load_n(&events_seq, __ATOMIC_SEQ_CST);
	uint32_t blocks = events.blocks;
	if ((seq & 1u) || seq != __atomic_load_n(&events_seq, __ATOMIC_SEQ_CST))
		return;
	if (!rate_at || now - rate_at >= 1000u) {
		events_rate = rate_at ? (uint16_t)((blocks - rate_blocks) * 1000u / (now - rate_at)) : 0;
		rate_at = now;
		rate_blocks = blocks;
	}
}

void p25_events_status(p25_events_status_t *out)
{
	*out = (p25_events_status_t){ .hz = status.hz, .active = events_mode && status.scanning,
		.failed = status.failed, .rate = events_rate };
	unsigned seq = __atomic_load_n(&events_seq, __ATOMIC_SEQ_CST);
	if (seq & 1u)
		return;
	p25_events_status_t v = *out;
	v.locked = v.active && events.blocks && events_ms - events.last_ms < 1500u;
	v.identity = v.locked && events.identity;
	v.count = events.total < P25_EVENTS_DEPTH ? events.total : P25_EVENTS_DEPTH;
	v.last_ms = events.last_ms;
	v.nac = events.nac;
	v.sysid = events.sysid;
	v.wacn = events.net ? events.wacn : UINT32_MAX;
	v.rfss = events.rfss;
	v.site = events.site;
	v.rssi = events.rssi;
	if (seq == __atomic_load_n(&events_seq, __ATOMIC_SEQ_CST))
		*out = v;
}

bool p25_events_row(unsigned i, p25_event_t *out)
{
	for (unsigned retry = 0; retry < 3; retry++) {
		unsigned seq = __atomic_load_n(&events_seq, __ATOMIC_SEQ_CST);
		unsigned total = events.total;
		if ((seq & 1u) || i >= total || i >= P25_EVENTS_DEPTH)
			return false;
		*out = events.row[(total - 1u - i) % P25_EVENTS_DEPTH];
		if (seq == __atomic_load_n(&events_seq, __ATOMIC_SEQ_CST))
			return true;
	}
	return false;
}
#endif

static void block(const uint8_t *blk, const p25_rx_unit_t *u)
{
	p25_tsbk_t m;
	p25_discovery_site_t *s = &candidate.site;
	bool parsed = p25_tsbk_parse(blk, &m);
	if (m.prot) return;
#if CONFIG_P25_EVENTS
	if (events_mode) {
		events_block(&m, u, parsed);
		return;
	}
#endif
	if (candidate.nac && s->nac != u->nac) { candidate.conflict = true; return; }
	candidate.nac = true;
	s->nac = u->nac;
	if (s->valid != UINT16_MAX) ++s->valid;
	if (u->rssi_dbm && (!s->rssi || u->rssi_dbm > s->rssi)) s->rssi = u->rssi_dbm;
	__atomic_store_n(&signal, true, __ATOMIC_RELEASE);
	if (!parsed) return;
	switch (m.kind) {
	case P25_TSBK_NET:
		if ((candidate.net || candidate.rfss) && s->sysid != m.u.net.sysid) candidate.conflict = true;
		if (candidate.net && s->wacn != m.u.net.wacn) candidate.conflict = true;
		s->wacn = m.u.net.wacn; s->sysid = m.u.net.sysid; s->lra = m.u.net.lra;
		s->channel = m.u.net.ch; s->ssc = m.u.net.ssc; candidate.net = true;
		break;
	case P25_TSBK_RFSS:
		if ((candidate.net || candidate.rfss) && s->sysid != m.u.site.sysid) candidate.conflict = true;
		if (candidate.rfss && (s->rfss != m.u.site.rfss || s->site != m.u.site.site)) candidate.conflict = true;
		s->sysid = m.u.site.sysid; s->rfss = m.u.site.rfss; s->site = m.u.site.site;
		s->lra = m.u.site.lra; s->channel = m.u.site.ch; s->ssc = m.u.site.ssc; candidate.rfss = true;
		break;
	case P25_TSBK_IDEN:
		add_detail((p25_discovery_detail_t){ .kind = m.kind, .u.plan = m.u.iden }); break;
	case P25_TSBK_ADJ:
		add_detail((p25_discovery_detail_t){ .kind = m.kind, .u.neighbor = {
			m.u.site.sysid, m.u.site.ch, m.u.site.rfss, m.u.site.site, m.u.site.lra, m.u.site.ssc } }); break;
	case P25_TSBK_SCCB:
		add_detail((p25_discovery_detail_t){ .kind = m.kind, .u.secondary = {
			{m.u.sccb.ch[0], m.u.sccb.ch[1]}, m.u.sccb.rfss, m.u.sccb.site } }); break;
	default: break;
	}
}

static void unit(const p25_rx_unit_t *u, void *ctx)
{
	(void)ctx;
	uint8_t blk[P25_TSBK_BYTES];
	if (u->nid_errs < 0) return;
	if (u->duid == P25_DUID_TSDU) {
		for (uint8_t k = 0; k < P25_TSDU_BLOCKS_MAX && u->nsyms >= p25_block_end_sym(k); ++k) {
			if (p25_block_get(u->air, k, blk) >= 0) block(blk, u);
			else if (candidate.site.invalid != UINT16_MAX) ++candidate.site.invalid;
		}
	} else if (u->duid == P25_DUID_PDU && p25_mbt_status(u, blk)) block(blk, u);
}

bool p25_discovery_begin(const hal_air_t *air, uint32_t start, uint32_t end)
{
	if (status.held || !air || !air->fit || !air->open || !air->close ||
	    !(air->fit(&p25_air_mode.profile) & AIR_FIT_RX) || !start || end < start) return false;
	provider = air;
	memset(&receive_only, 0, sizeof receive_only);
	receive_only.fit = fit_rx;
	receive_only.open = air->open;
	receive_only.close = air->close;
	receive_only.rx_restart = air->rx_restart;
	status = (p25_discovery_status_t){ .start = start, .end = end, .hz = start,
		.total = (end - start) / P25_DISCOVERY_STEP + 1u, .held = true, .scanning = true };
	used = 0;
	preset_hz = NULL;
	return true;
}

static bool begin_preset(const hal_air_t *air, const uint32_t *frequencies, unsigned count)
{
	if (!p25_discovery_begin(air, frequencies[0], frequencies[count - 1]))
		return false;
	status.total = count;
	preset_hz = frequencies;
	return true;
}

bool p25_discovery_begin_nsw(const hal_air_t *air)
{
	return begin_preset(air, nsw_control_hz, NSW_CONTROL_COUNT);
}

bool p25_discovery_begin_vic(const hal_air_t *air)
{
	return begin_preset(air, vic_control_hz, VIC_CONTROL_COUNT);
}

bool p25_discovery_open(void)
{
	static const air_session_ops_t ops = {0};
	memset(&candidate, 0, sizeof candidate);
	candidate.site.hz = status.hz;
	__atomic_store_n(&signal, false, __ATOMIC_RELEASE);
	p25_rx_init(&rx, P25_NAC_ANY, unit, NULL, NULL);
	rx.trunk = true;
	return air_session_open(&session, &receive_only, &p25_air_mode, &rx, frame, NULL, P25_UNIT_SYMS_MAX, &ops, NULL);
}

bool p25_discovery_signal(void) { return __atomic_load_n(&signal, __ATOMIC_ACQUIRE); }

void p25_discovery_finish_frequency(int16_t rssi)
{
	air_session_close(&session); // provider callbacks have stopped before reading the candidate
	p25_discovery_site_t *s = &candidate.site;
	if (!s->rssi) s->rssi = rssi;
	for (unsigned k = 0; k < candidate.n; ++k) {
		const p25_discovery_detail_t *d = &candidate.detail[k];
		if (d->kind == P25_TSBK_IDEN && d->u.plan.id == s->channel >> 12 &&
		    d->u.plan.base <= UINT32_MAX / 5u && d->u.plan.spacing && d->u.plan.slots)
			s->advertised_hz = p25_chan_hz(s->channel, d->u.plan.base * 5u,
						      (uint16_t)(d->u.plan.spacing * 25u), d->u.plan.slots);
	}
	if (candidate.net && candidate.rfss && !candidate.conflict) {
		if (candidate.dropped && status.dropped != UINT16_MAX) ++status.dropped;
		unsigned i;
		for (i = 0; i < status.count; ++i)
			if (sites[i].nac == s->nac && sites[i].wacn == s->wacn && sites[i].sysid == s->sysid &&
			    sites[i].rfss == s->rfss && sites[i].site == s->site) break;
		if (i == P25_DISCOVERY_MAX) { if (status.dropped != UINT16_MAX) ++status.dropped; }
		else {
			if (i == status.count) { sites[i] = *s; ++status.count; }
			else if ((s->advertised_hz == s->hz && sites[i].hz != s->hz) ||
				 (sites[i].advertised_hz != sites[i].hz && ((s->rssi && (!sites[i].rssi || s->rssi > sites[i].rssi)) ||
				 (!s->rssi && !sites[i].rssi && s->valid > sites[i].valid)))) sites[i] = *s;
			for (unsigned j = 0; j < candidate.n; ++j) {
				p25_discovery_detail_t d = candidate.detail[j];
				d.owner = (uint8_t)i;
				unsigned k;
				for (k = 0; k < used; ++k)
					if (details[k].owner == i && same_detail(&details[k], &d)) break;
				if (k < P25_DISCOVERY_DETAILS) { details[k] = d; if (k == used) ++used; }
				else if (status.dropped != UINT16_MAX) ++status.dropped;
			}
		}
	} else if (p25_discovery_signal()) ++status.partial;
	++status.checked;
	if (preset_hz) {
		if (status.checked < status.total)
			status.hz = preset_hz[status.checked];
		else
			status.scanning = false;
	} else if (status.end - status.hz < P25_DISCOVERY_STEP) status.scanning = false;
	else status.hz += P25_DISCOVERY_STEP;
}

void p25_discovery_cancel(void) { air_session_close(&session); status.scanning = false; }
void p25_discovery_stop(void)
{
	p25_discovery_cancel();
	status.held = false;
#if CONFIG_P25_EVENTS
	events_mode = false;
#endif
}
void p25_discovery_fail(void) { status.failed = true; status.scanning = false; air_session_close(&session); }
void p25_discovery_status(p25_discovery_status_t *out) { *out = status; }
bool p25_discovery_result(unsigned index, p25_discovery_site_t *out)
{
	if (index >= status.count) return false;
	*out = sites[index]; return true;
}
bool p25_discovery_detail(unsigned site, unsigned index, p25_discovery_detail_t *out)
{
	for (unsigned i = 0; i < used; ++i)
		if (details[i].owner == site && index-- == 0) { *out = details[i]; return true; }
	return false;
}
#endif
