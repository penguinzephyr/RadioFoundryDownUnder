// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Signal Finder's sweep (core/finder/finder.c) with fake modes: ranges and presets, the order modes look in, a mode
// that can't look on a frequency, FM suppressed where a
// digital mode named the frequency, the hit limit, and a stop that lists nothing from an unfinished look.
#include <stdio.h>
#include <string.h>

#include "finder/finder.h"
#include "finder/finder_presets.h"

static int failures, checks;
#define CHECK(c, ...) do { checks++; if (!(c)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

// The fake air: what each mode identifies, by frequency
static uint32_t p25_hz, nxdn_hz, nxdn_low, nxdn_high;
static uint8_t nxdn_ran;
static int16_t fm_floor = -110;
static bool every_nxdn;		// NXDN identifies something (a new RAN each time) on every frequency
static int opens[FINDER_MODES], closes[FINDER_MODES];
static uint32_t at;

static bool can_yes(const hal_air_t *air) { (void)air; return true; }
static bool can_no(const hal_air_t *air) { (void)air; return false; }

static bool p25_open(const hal_air_t *air, uint32_t hz) { (void)air; at = hz; opens[FINDER_P25]++; return true; }
static bool p25_signal(void) { return at == p25_hz; }
static bool p25_close(int16_t rssi, finder_hit_t *out)
{
	(void)rssi;
	closes[FINDER_P25]++;
	if (at != p25_hz) return false;
	out->id.p25.nac = 0x293;
	out->id.p25.sysid = 0x2D1;
	return true;
}

// NXDN looks only inside its band
static bool nxdn_open(const hal_air_t *air, uint32_t hz)
{
	(void)air;
	if (hz < nxdn_low || hz > nxdn_high) return false;
	at = hz;
	opens[FINDER_NXDN]++;
	return true;
}
static bool nxdn_close(int16_t rssi, finder_hit_t *out)
{
	(void)rssi;
	closes[FINDER_NXDN]++;
	if (every_nxdn) {
		out->id.nxdn.ran = nxdn_ran++;
		return true;
	}
	if (at != nxdn_hz) return false;
	out->id.nxdn.ran = nxdn_ran;
	return true;
}

static bool fm_open(const hal_air_t *air, uint32_t hz) { (void)air; at = hz; opens[FINDER_FM]++; return true; }
static bool fm_close(int16_t rssi, finder_hit_t *out) { (void)out; closes[FINDER_FM]++; return rssi >= fm_floor; }

static const finder_mode_t p25 = { FINDER_P25, 250, 4000, can_yes, p25_open, p25_signal, p25_close };
static const finder_mode_t nxdn = { FINDER_NXDN, 300, 1500, can_yes, nxdn_open, NULL, nxdn_close };
static const finder_mode_t ysf = { FINDER_YSF, 300, 1500, can_no, NULL, NULL, NULL };
static const finder_mode_t fm = { FINDER_FM, 60, 60, NULL, fm_open, NULL, fm_close };
const finder_mode_t *const finder_modes[FINDER_MODES] = { &p25, &nxdn, &ysf, NULL, &fm };

// Every look on every frequency, as the radio task does, with rssi at each look's end
static void sweep(int16_t rssi)
{
	do {
		while (finder_open_next()) {
			(void)finder_signal();
			finder_close(rssi);
		}
	} while (finder_next());
}

static void reset(void)
{
	finder_stop();
	memset(opens, 0, sizeof opens);
	memset(closes, 0, sizeof closes);
	p25_hz = nxdn_hz = 0;
	nxdn_low = 0;
	nxdn_high = UINT32_MAX;
	every_nxdn = false;
}

static void test_begin(void)
{
	reset();
	CHECK(finder_receivable(NULL, FINDER_ALL) ==
	      (FINDER_BIT(FINDER_P25) | FINDER_BIT(FINDER_NXDN) | FINDER_BIT(FINDER_FM)), "YSF can't, DMR not built");
	CHECK(!finder_begin(NULL, FINDER_ALL, 0, 100000, 12500), "no start");
	CHECK(!finder_begin(NULL, FINDER_ALL, 200000, 100000, 12500), "end before start");
	CHECK(!finder_begin(NULL, FINDER_ALL, 100000, 200000, 1000), "step too small");
	CHECK(!finder_begin(NULL, FINDER_ALL, 100000, 110000, 12500), "range not a whole number of steps");
	CHECK(!finder_begin(NULL, FINDER_BIT(FINDER_YSF) | FINDER_BIT(FINDER_DMR), 100000, 125000, 12500),
	      "no mode this radio receives");
	CHECK(finder_begin(NULL, FINDER_ALL, 100000, 125000, 12500), "a range");
	finder_status_t st;
	finder_status(&st);
	CHECK(st.held && st.scanning && st.total == 3 && st.hz == 100000 && st.preset == -1 && st.asked == FINDER_ALL,
	      "status at the start");
	CHECK(!finder_begin(NULL, FINDER_ALL, 100000, 125000, 12500), "one sweep at a time");
	CHECK(finder_frequency() == 100000, "first frequency");
}

static void test_range(void)
{
	reset();
	p25_hz = 112500;
	nxdn_hz = 125000;
	nxdn_ran = 5;
	nxdn_low = 110000;	// NXDN can't look at 100 kHz
	CHECK(finder_begin(NULL, FINDER_ALL, 100000, 125000, 12500), "begin");
	CHECK(finder_open_next(), "P25 first");
	finder_status_t st;
	finder_status(&st);
	CHECK(st.mode == FINDER_P25 && finder_dwell() == 250, "P25's first look");
	finder_close(-90);
	CHECK(finder_open_next(), "then FM (NXDN out of band, YSF can't)");
	finder_status(&st);
	CHECK(st.mode == FINDER_FM, "FM after P25 at 100 kHz: %u", st.mode);
	finder_close(-120);
	CHECK(!finder_open_next() && finder_next(), "next frequency");
	CHECK(finder_frequency() == 112500, "second frequency");
	CHECK(finder_open_next() && finder_signal() && finder_dwell() == 4000, "P25 hears its mode: the longer look");
	finder_close(-70);
	sweep(-70);
	finder_status(&st);
	CHECK(st.held && !st.scanning && st.checked == 3, "the sweep ended: checked %u", st.checked);
	CHECK(opens[FINDER_P25] == 3 && opens[FINDER_NXDN] == 2 && opens[FINDER_FM] == 3, "looks: %d %d %d",
	      opens[FINDER_P25], opens[FINDER_NXDN], opens[FINDER_FM]);
	CHECK(st.count == 2, "P25 at 112.5, NXDN at 125, no FM where they named it: %u hits", st.count);
	finder_hit_t h;
	CHECK(finder_result(0, &h) && h.mode == FINDER_P25 && h.hz == 112500 && h.id.p25.nac == 0x293 && h.rssi == -70,
	      "the P25 hit");
	CHECK(finder_result(1, &h) && h.mode == FINDER_NXDN && h.hz == 125000 && h.id.nxdn.ran == 5, "the NXDN hit");
	CHECK(!finder_result(2, &h), "no third hit");
	CHECK(finder_frequency() == 0, "nothing more to tune");
}

static void test_fm(void)
{
	reset();
	CHECK(finder_begin(NULL, FINDER_BIT(FINDER_FM), 100000, 100000, 12500), "one frequency, FM only");
	sweep(-100);
	finder_status_t st;
	finder_status(&st);
	CHECK(st.count == 1, "a carrier above the floor");
	finder_stop();
	CHECK(finder_begin(NULL, FINDER_BIT(FINDER_FM), 100000, 100000, 12500), "again, weaker");
	sweep(-115);
	finder_status(&st);
	CHECK(st.count == 0, "no carrier below the floor");
	finder_stop();

}

static void test_limit_and_stop(void)
{
	reset();
	every_nxdn = true;
	nxdn_ran = 0;
	uint32_t n = FINDER_MAX + 4u;
	CHECK(finder_begin(NULL, FINDER_BIT(FINDER_NXDN), 100000, 100000 + (n - 1u) * 12500u, 12500), "a long range");
	sweep(-90);
	finder_status_t st;
	finder_status(&st);
	CHECK(st.count == FINDER_MAX && st.dropped == 4, "the limit: %u kept, %u dropped", st.count, st.dropped);

	reset();
	p25_hz = 100000;
	CHECK(finder_begin(NULL, FINDER_BIT(FINDER_P25), 100000, 112500, 12500), "begin");
	CHECK(finder_open_next(), "a look");
	finder_stop();
	finder_status(&st);
	CHECK(!st.held && !st.scanning && st.count == 0 && closes[FINDER_P25] == 1,
	      "stop closes the look and lists nothing from it");
	CHECK(finder_begin(NULL, FINDER_BIT(FINDER_P25), 100000, 112500, 12500), "begin after stop");
	finder_fail();
	finder_status(&st);
	CHECK(st.held && st.failed && !st.scanning, "a failure keeps the receiver until stop");
	finder_stop();
}

static void test_presets(void)
{
	reset();
	for (unsigned p = 0; p < FINDER_PRESETS; p++) {
		const finder_preset_t *pr = &finder_presets[p];
		CHECK(pr->count > 0 && pr->hz != NULL, "preset %u has frequencies", p);
		for (unsigned i = 1; i < pr->count; i++)
			CHECK(pr->hz[i] > pr->hz[i - 1u], "preset %u ascending at %u", p, i);
	}
	CHECK(finder_presets[FINDER_PRESET_NSW_PSN].count == 137, "the NSW list");
	CHECK(finder_presets[FINDER_PRESET_VIC_PSN].count == 88 && finder_presets[FINDER_PRESET_VIC_PSN].hz[0] == 165375000u,
	      "the VIC list");
	CHECK(finder_presets[FINDER_PRESET_AU_UHF_CB].count == 80 && finder_presets[FINDER_PRESET_AU_UHF_CB].hz[0] == 476425000u,
	      "UHF CB channel 1");
	CHECK(!finder_begin_preset(NULL, FINDER_ALL, FINDER_PRESETS), "no such preset");
	CHECK(finder_begin_preset(NULL, FINDER_BIT(FINDER_FM), FINDER_PRESET_AU_UHF_CB), "a preset");
	finder_status_t st;
	finder_status(&st);
	CHECK(st.preset == FINDER_PRESET_AU_UHF_CB && st.total == 80 && st.hz == 476425000u && st.step == 0, "preset status");
	CHECK(finder_next() && finder_frequency() == 476437500u, "the list's second entry");
	finder_stop();
}

int main(void)
{
	test_begin();
	test_range();
	test_fm();
	test_limit_and_stop();
	test_presets();
	printf("# finderTest: %d checks, %s\n", checks, failures ? "FAILED" : "PASSED");
	return failures != 0;
}
