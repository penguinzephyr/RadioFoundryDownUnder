<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The RadioFoundry Authors -->
# Signal Finder

A receive-only sweep that tries every mode the radio can receive on each frequency of a range or a preset list, and
lists what it identified. Enabled by `CONFIG_SIGNAL_FINDER=y` ([build configuration](../build-config.md)). Needs FM or
an air-framed mode (P25, NXDN or YSF). Opened from **Custom Tools > Signal Finder**.

The code is in `core/finder/`: the sweep (`finder.c`), one module per mode (`finder_modes.c`) and the frequency lists
(`finder_presets.c`). The radio task drives it (`core/radio/radio_sm.c`, `finder_tick`).

## 1. What it finds

| Mode | Needs | Look (ms) | Longer look when heard (ms) | Identifies |
|---|---|---|---|---|
| P25 | `CONFIG_P25_TRUNK`, an air provider that receives P25 | 250 | 4000 | NAC, WACN, system ID, RFSS and site, from a control channel's network and RFSS status ([P25 Site Finder](p25-discovery.md) rules) |
| NXDN | `CONFIG_NXDN`, an air provider that receives NXDN 4800 | 300 | 1500 | RAN |
| YSF | `CONFIG_YSF`, an air provider that receives C4FM | 300 | 1500 | DG-ID |
| DMR | not written | | | color code, timeslot, last source and talk group (planned) |
| FM | `CONFIG_FM` | 60 | 60 | a carrier at or above -110 dBm, with its RSSI |

A mode the radio can't receive is shown as **Not on this radio** and is never tried. Which modes a radio receives is in
[feature-matrix.md](../feature-matrix.md).

Not written yet, marked `TODO` in `finder_modes.c`:

- **DMR.** The DMR receive path is the modem and call layer, not the air interface. A finder module needs the call
  layer to accept any color code (`cc_any`) and report one decoded burst header without starting a call.
- **NXDN 9600** and the NXDN source and destination of the last call.
- **YSF callsign** from the header's CSD.
- **FM tone.** CTCSS or DCS measured on the carrier.

## 2. The sweep

For each frequency the radio task:

1. Tunes the receiver at 12.5 kHz bandwidth and waits 50 ms. A frequency outside the radio's receive bands or outside
   the listening band is skipped and counted as checked.
2. Opens each enabled mode in the order P25, NXDN, YSF, DMR, FM. A mode whose `open` refuses the frequency (outside
   its band) is skipped.
3. Holds each look for the mode's look time. When the mode reports its signal, the look runs to the longer time.
4. Closes the look with the receiver's RSSI. The mode fills in a hit when it identified something.
5. Moves to the next frequency after the last mode.

FM is tried last. A carrier on a frequency where a digital mode already identified something is not listed again as FM.

The sweep skips frequencies the receiver cannot tune. If none can be tuned, Signal Finder reports a failure and restores the original channel.

The receiver stays with Signal Finder from the start until **Stop**, including after the sweep ends, so the results
can be read without another tool taking the receiver. Leaving the screen stops the sweep and returns the receiver to
the selected channel.

## 3. Receive only

- Each air-framed mode opens its session through a provider wrapper whose `fit` has the transmit flag removed.
- While the sweep holds the receiver, the radio task records PTT but never keys, and refuses bench and air TX requests
  (`tx_held`).
- One receive-only tool at a time. Signal Finder refuses to start while P25 Site Finder, Pager RX, the waterfall,
  ACARS RX, a scan, a satellite pass, the hotspot or the bench holds the receiver, or while Pager TX is sending a
  page. Those refuse to start while it holds the receiver. The screen names the tool that holds the receiver.
- Nothing is written to the codeplug or flash.

## 4. Ranges and presets

A range is a start and end frequency and a step of 6.25, 12.5 or 25 kHz. The end must be a whole number of steps from
the start. The step is at least 2.5 kHz (`FINDER_STEP_MIN`).

A preset is a list in `finder_presets.c`, ascending, with the modes it is meant for. Choosing a preset on the screen
sets the mode toggles to those modes. They can still be changed.

| Preset | Frequencies | Modes |
|---|---|---|
| NSW Preset | 137 published control channels of the NSW public safety network | P25 |
| VIC Preset | 88 listed control channels from 165.3750 to 168.1875 MHz | P25 |
| UHF CB (AU) | 80 channels from 476.425 MHz in 12.5 kHz steps | FM |

P25 Site Finder and P25T Roam use the same NSW and VIC lists. To add a region, add a list and its entry in `finder_preset_t finder_presets[]`,
and a `TRN` name key.

## 5. Results

Up to 48 hits (`FINDER_MAX`) are kept in RAM until the next sweep or a restart. Further hits are counted in
**Results dropped**. One hit per frequency, mode and identity: when a later look finds the same identity, `seen`
counts it and the stronger RSSI is kept.

The screen shows the sweep's settings, one row per mode, then **Scanning frequency**, **Frequencies checked**,
**Signals found** and **Results dropped**, then one row per hit: the frequency and mode, and what the mode identified.

## 6. Adding a mode

A mode is a `finder_mode_t` in `finder_modes.c`, in `finder_modes[]` at its `finder_mode_id_t`:

- `can(air)`: whether this radio can receive the mode. Ask the provider's `fit` with the mode's profile; don't test a
  radio.
- `open(air, hz)`: start receiving. Return false to skip the frequency.
- `signal()`: true once something of this mode was heard (sync, a valid frame). It lengthens the look.
- `close(rssi, out)`: stop receiving and fill in `out->id` when the look identified something.

Every mode shares one receiver. Keep a mode's state in the shared `work` union.

## 7. Tests

- `finderTest`: the sweep with fake modes. Ranges, presets, mode order, a mode refusing a frequency, FM suppressed where
  a digital mode named the frequency, the hit limit, and stop and fail.
- `radioCoreTestDiscovery` (`test_signal_finder`): a sweep in the radio core against the synthetic P25 site. P25
  identifies the site, FM lists the other frequencies when a carrier is present, nothing keys under PTT, bench or air
  TX requests, another receive-only tool is refused, stop returns the receiver to the channel, and a preset walks its
  list.
- `uiFlowTestFinder` and `uiFlowTestCustomTools`: the screen opens from Custom Tools, starts and stops, lists hits,
  takes a preset, marks a mode the radio can't receive, toggles a mode, and stops when closed.

No HIL test yet. The look times, the FM threshold and each mode on live signals need checking on a radio.
