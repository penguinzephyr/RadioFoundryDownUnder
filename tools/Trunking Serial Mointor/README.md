<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The RadioFoundry Authors -->

# P25T roaming monitor

This directory contains a read-only P25T dashboard, its local HTTP bridge, and radio-free tests. The bridge imports
`DebugLink` from the shared `../rfoundry_debug.py`; it does not include a second debug-link implementation.

## Demo without a radio

From the repository root, run:

```sh
python3 "tools/Trunking Serial Mointor/p25t_dashboard_server.py" --demo
```

Open http://127.0.0.1:8765/ in a browser. The page is labelled `DEMO` and uses synthetic data; no radio hardware or
serial port is accessed. Use `--http-port PORT` to select another local HTTP port and `--interval SECONDS` to change
the update interval.

In PowerShell, quote the complete path because the directory name contains spaces:

```powershell
py "tools/Trunking Serial Mointor/p25t_dashboard_server.py" --demo
```

You can also change into the directory first:

```powershell
cd "tools/Trunking Serial Mointor"
py p25t_dashboard_server.py --demo
```

Opening `p25t_dashboard.html` directly in a browser also starts its built-in synthetic demo. Both demo paths change the
synthetic site after the eleventh poll so the site-history behavior can be exercised without a radio.

## Live radio data

Live mode needs Python 3 and pyserial. Connect a radio with a RadioFoundry debug link, then select its serial device:

```sh
python3 "tools/Trunking Serial Mointor/p25t_dashboard_server.py" --port /dev/ttyACM0
```

On Windows, use the radio's COM port:

```powershell
py "tools/Trunking Serial Mointor/p25t_dashboard_server.py" --port COM3
```

Open http://127.0.0.1:8765/. If `--port` is omitted, `rfoundry_debug.py` uses its normal radio discovery or
`RFOUNDRY_PORT` setting. The monitor only requests version and paged views with the `p25t.` prefix from `p25_trunk`
and the `rssi` prefix from `core`.

## Traffic and call history

The normalized state includes the real debug-link fields `p25t.tg`, `p25t.src`, `p25t.dst`, `p25t.unit_call`, and
`p25t.enc`. The **Live traffic** panel shows the current voice call's group talkgroup or unit destination, source,
voice frequency, site, and encrypted status. A unit call uses `dst`; a group call uses `tg`. Missing, zero, or
not-heard values are labelled instead of being filled with invented values.

`/api/state` includes `traffic` (the active call, or `null`) and `traffic_history` (newest first, including the active
call). The host keeps up to 100 call segments in each of the live and demo modes. A segment starts when voice starts,
when its target or voice channel changes, or when a new call starts after leaving voice. Polling an unchanged active
call updates its duration without adding duplicates. Voice exit, a target/channel change, a mode change, or a link
disconnect finalizes the segment with its end time and duration. History entries contain start, end, duration, target,
source, voice channel, site, and encrypted status. The direct-file demo generates explicitly synthetic calls and keeps
the same UI and history behavior.

## Site history and raw debug-link data

`/api/state` includes `site_history`, newest first, with up to 100 segments in each of the live and demo modes. A segment
starts when a known P25T site or control-channel identity is first seen and when RFSS, site, WACN, System ID, NAC, control
channel, or control-channel frequency changes. Unchanged polls update its duration and available RSSI without adding a
duplicate. Entries contain start, end, duration, active, RFSS/site, WACN/System ID/NAC, control channel/frequency, and
RSSI when available. A site change, mode change, or disconnect finalizes the active segment. For site-change detection,
missing and unknown/not-heard fields retain the last known identity value rather than causing a site change. An all-unknown
sample leaves the active segment unchanged; a later genuinely different known identity finalizes it and starts a new
segment. This retention affects only site-change detection; raw and current-state values still report missing or unknown
values. The **Site history** panel shows the same data, and site changes appear in the event timeline.

The model also preserves the original `p25_trunk` and `core` dictionaries as `raw_data` in `/api/state`; normalized state
is unchanged. **Raw debug-link data** is a closed-by-default collapsible panel with human-readable field names, raw keys,
raw values, and source views. It includes core RSSI and synthetic demo values, uses text rendering, and reports missing
or disconnected data explicitly. Hover or keyboard-focus an important field or counter to see its explanation.

This dashboard is a read-only debug-link monitor and **does not provide audio**. Listening to call audio requires a
separate USRP/PPP audio path; no audio firmware is changed by this tool.

## Roam Bench

The **Roam Bench** panel is available through the local HTTP bridge in both live and labelled demo modes. Start,
stop, clear, and CSV export affect only the host's local bench state. The bridge remains bound to `127.0.0.1`; these
controls do not send debug-link or radio commands. Each mode has its own bounded capture of up to 600 timestamped
samples. Samples include RSSI, follower and call state, site identity, control/voice channels, and counters. The
summary reports site changes and minimum/maximum nonzero RSSI.

Use **Start capture**, **Stop capture**, **Clear capture**, and **CSV download** in the panel. The same operations are
available at `POST /api/bench/start`, `POST /api/bench/stop`, `POST /api/bench/clear`, and
`GET /api/bench/capture.csv`. `/api/state` exposes the current mode's capture as `roam_bench`, including its samples,
summary, duration, and latest scenario result. A CSV request may use `?mode=live` or `?mode=demo` to select a mode.

The scenario selector runs a host-side model with explicit synthetic threshold and hysteresis inputs. It models
nonzero RSSI averaging, two-second weak persistence, 500 ms sample freshness, recovery and candidate margin,
verified candidate identity, and voice/PTT/pending-request suppression. Select a scenario and choose **Run scenario**
to see expected and observed results and PASS/FAIL. **HOST MODEL / SYNTHETIC results do not validate live RF roaming
or radio behavior.** Opening the HTML directly with `file:` disables bench controls and shows a bridge-required
notice; it does not invent a live capture.

## Tests

Run the focused tests from this directory. They use fake links and a loopback HTTP server, not radio hardware:

```sh
cd "tools/Trunking Serial Mointor"
python3 -m unittest -v test_p25t_dashboard.py
```

In PowerShell:

```powershell
cd "tools/Trunking Serial Mointor"
py -m unittest -v test_p25t_dashboard.py
```
