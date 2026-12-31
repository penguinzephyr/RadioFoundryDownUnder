// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Signal Finder's mode modules (docs/spec/signal-finder.md 3). The air-framed modes (P25, NXDN, YSF) open a
// receive-only session on the board's air interface provider, as P25 Site Finder does; one mode looks at a time, so
// their receivers share one piece of memory. DMR and the FM carrier go through the radio's own receiver
#include "config.h"
#if CONFIG_SIGNAL_FINDER
#include "finder.h"
#include <string.h>
#if CONFIG_AIR
#include "air/air_session.h"
#endif
#if CONFIG_P25_PROBE
#include "p25/p25_discovery.h"
#endif
#if CONFIG_NXDN
#include "nxdn/nxdn.h"
#endif
#if CONFIG_YSF
#include "ysf/ysf.h"
#endif

#if CONFIG_AIR && (CONFIG_P25_PROBE || CONFIG_NXDN || CONFIG_YSF)
static bool air_can(const hal_air_t *air, const air_mode_t *mode)
{
	return air && air->fit && (air->fit(&mode->profile) & AIR_FIT_RX);
}
#endif

#if CONFIG_AIR && (CONFIG_NXDN || CONFIG_YSF)
static const hal_air_t *provider;
static uint32_t fit_rx(const air_profile_t *p) { return provider->fit(p) & ~((uint32_t)AIR_FIT_TX); }

// air, with transmit taken out of what it fits: nothing here keys the radio
static bool finder_air_rx_only(const hal_air_t *air, hal_air_t *out)
{
	if (!air || !air->fit || !air->open || !air->close)
		return false;
	provider = air;
	memset(out, 0, sizeof *out);
	out->fit = fit_rx;
	out->open = air->open;
	out->close = air->close;
	out->rx_restart = air->rx_restart;
	return true;
}

static air_session_t session;
static hal_air_t receive_only;
static volatile bool heard;	// set from the provider's callbacks, read by the radio task

// One receiver at a time: the mode looking now owns this
static union {
#if CONFIG_NXDN
	struct { nxdn_rx_t rx; uint8_t frame[NXDN_FRAME_BYTES]; } nxdn;
#endif
#if CONFIG_YSF
	struct { ysf_rx_t rx; uint8_t frame[YSF_FRAME_BYTES]; } ysf;
#endif
	uint8_t none;
} work;

// What the look saw, written by the callbacks before heard is set
static struct { uint8_t ran, dgid; bool named; } seen;

static bool session_open(const hal_air_t *air, const air_mode_t *mode, void *ctx, uint8_t *frame, uint16_t syms)
{
	static const air_session_ops_t ops = {0};
	__atomic_store_n(&heard, false, __ATOMIC_RELEASE);
	memset(&seen, 0, sizeof seen);
	return finder_air_rx_only(air, &receive_only) &&
	       air_session_open(&session, &receive_only, mode, ctx, frame, NULL, syms, &ops, NULL);
}

static bool air_signal(void) { return __atomic_load_n(&heard, __ATOMIC_ACQUIRE); }
#endif

// ── P25: the site finder's own decoding, one frequency at a time ──
#if CONFIG_P25_PROBE
static bool p25_can(const hal_air_t *air) { return air_can(air, &p25_air_mode); }
static bool p25_open(const hal_air_t *air, uint32_t hz) { return p25_discovery_probe_open(air, hz); }
static bool p25_signal(void)
{
	// p25_discovery_signal reads the same flag for the probe as for the sweep
	return p25_discovery_signal();
}
static bool p25_close(int16_t rssi, finder_hit_t *out)
{
	p25_discovery_site_t s;
	if (!p25_discovery_probe_close(rssi, &s))
		return false;
	out->rssi = s.rssi;
	out->id.p25.wacn = s.wacn;
	out->id.p25.nac = s.nac;
	out->id.p25.sysid = s.sysid;
	out->id.p25.rfss = s.rfss;
	out->id.p25.site = s.site;
	return true;
}
static const finder_mode_t p25_mode = { FINDER_P25, 250, 4000, p25_can, p25_open, p25_signal, p25_close };
#endif

// ── NXDN: a frame whose SACCH decodes names the RAN. 4800 bit/s only for now (9600: TODO, the second air mode) ──
#if CONFIG_NXDN
static void nxdn_frame(const nxdn_rx_frame_t *f, void *ctx)
{
	(void)ctx;
	if (f->sacch_errs < 0 || seen.named)
		return;
	seen.ran = NXDN_SR_RAN(f->sacch[0]);
	seen.named = true;
	__atomic_store_n(&heard, true, __ATOMIC_RELEASE);
}
static bool nxdn_can(const hal_air_t *air) { return air_can(air, &nxdn_air_mode); }
static bool nxdn_open(const hal_air_t *air, uint32_t hz)
{
	(void)hz;
	nxdn_rx_init(&work.nxdn.rx, NXDN_RAN_ANY, nxdn_frame, NULL, NULL);
	return session_open(air, &nxdn_air_mode, &work.nxdn.rx, work.nxdn.frame, NXDN_FRAME_SYMS);
}
static bool nxdn_close(int16_t rssi, finder_hit_t *out)
{
	air_session_close(&session);	// the callbacks have stopped before seen is read
	if (!seen.named)
		return false;
	out->rssi = rssi;
	out->id.nxdn.ran = seen.ran;	// src, dst: TODO, from the call layer's VCALL (nxdn_call_rx_t)
	return true;
}
static const finder_mode_t nxdn_mode = { FINDER_NXDN, 300, 1500, nxdn_can, nxdn_open, air_signal, nxdn_close };
#endif

// ── YSF: a frame whose FICH decodes names the DG-ID ──
#if CONFIG_YSF
static void ysf_frame(const ysf_rx_frame_t *f, void *ctx)
{
	(void)ctx;
	if (f->fich_errs < 0 || seen.named)
		return;
	seen.dgid = f->fich.dgid;
	seen.named = true;
	__atomic_store_n(&heard, true, __ATOMIC_RELEASE);
}
static bool ysf_can(const hal_air_t *air) { return air_can(air, &ysf_air_mode); }
static bool ysf_open(const hal_air_t *air, uint32_t hz)
{
	(void)hz;
	ysf_rx_init(&work.ysf.rx, ysf_frame, NULL, NULL);
	return session_open(air, &ysf_air_mode, &work.ysf.rx, work.ysf.frame, YSF_FRAME_SYMS);
}
static bool ysf_close(int16_t rssi, finder_hit_t *out)
{
	air_session_close(&session);
	if (!seen.named)
		return false;
	out->rssi = rssi;
	out->id.ysf.dgid = seen.dgid;	// the caller's callsign: TODO, from the header's CSD (ysf_csd_get)
	return true;
}
static const finder_mode_t ysf_mode = { FINDER_YSF, 300, 1500, ysf_can, ysf_open, air_signal, ysf_close };
#endif

// ── DMR: not written. It needs a receive-only look through the DMR call layer with any color code (the modem's
// cc_any receive) and hear-all, reporting the color code, slot and the call's IDs (docs/spec/signal-finder.md 3.4).
// Until then can() says no, so a sweep asked for DMR leaves it out and the screen says so ──
#if CONFIG_DMR
static bool dmr_can(const hal_air_t *air) { (void)air; return false; }
static bool dmr_open(const hal_air_t *air, uint32_t hz) { (void)air; (void)hz; return false; }
static bool dmr_close(int16_t rssi, finder_hit_t *out) { (void)rssi; (void)out; return false; }
static const finder_mode_t dmr_mode = { FINDER_DMR, 0, 0, dmr_can, dmr_open, NULL, dmr_close };
#endif

// ── FM: a carrier above the threshold that no digital mode named. The tone (CTCSS or DCS): TODO, the subtone
// detector on an FM look ──
#if CONFIG_FM
#define FINDER_FM_DBM	(-110)
static bool fm_open(const hal_air_t *air, uint32_t hz) { (void)air; (void)hz; return true; }
static bool fm_close(int16_t rssi, finder_hit_t *out)
{
	if (!rssi || rssi < FINDER_FM_DBM)
		return false;
	out->rssi = rssi;
	return true;
}
static const finder_mode_t fm_mode = { FINDER_FM, 60, 60, NULL, fm_open, NULL, fm_close };
#endif

const finder_mode_t *const finder_modes[FINDER_MODES] = {
#if CONFIG_P25_PROBE
	[FINDER_P25] = &p25_mode,
#endif
#if CONFIG_NXDN
	[FINDER_NXDN] = &nxdn_mode,
#endif
#if CONFIG_YSF
	[FINDER_YSF] = &ysf_mode,
#endif
#if CONFIG_DMR
	[FINDER_DMR] = &dmr_mode,
#endif
#if CONFIG_FM
	[FINDER_FM] = &fm_mode,
#endif
};
#endif
