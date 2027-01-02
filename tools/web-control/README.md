<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The RadioFoundry Authors -->
<!-- Copyright (c) 2027 Rodney Grech -->

# Local browser control and receive audio

Run this tool from a checkout with `CONFIG_VOICE_STREAM=y` firmware installed.
It uses the existing serial debug client and AIR command extensions. It binds
only to 127.0.0.1, validates the Host header and requires a page token for control.
No PTT, microphone input or emergency control is exposed.

## Start

Install Python 3.10 or later, pyserial and Node.js, then run:

```sh
python -m pip install pyserial
cd tools/web-control
npm ci
node install-vocoder.mjs
python server.py --port COM4
```

On Linux, use the radio's serial device for `--port`. Open
<http://127.0.0.1:8765/>, select **Connect radio**, then **Listen**. Disconnect
before programming or flashing. Closing the page stops voice export but leaves
the server's serial connection open; use **Disconnect** to release it.

The host-only decoder is pinned to `@blip25/vocoder-decode` 1.3.0 through the npm
lockfile. The install script copies its complete package, including MIT license,
attribution and patent notice, into ignored `vendor/vocoder`. No decoder code or
codec binary is linked into firmware or committed here.

## Playback defaults

- Decode clear P25 Phase 1 IMBE and Phase 2 AMBE at 8 kHz.
- Poll every 80 ms, with a 350 ms playback buffer and 1.2 s backlog limit.
- Preserve contiguous scheduling until the deadline is within 5 ms.
- Apply gain 6, a 100 Hz high-pass, +3 dB at 450 Hz (Q 0.7), and a -2 dB shelf at 2.4 kHz.
- Limit at -6 dB with 6 dB knee, 12:1 ratio, 3 ms attack and 150 ms release.
- Show live serial status in the main console; capture optional screen snapshots only on request while not listening.

The owner confirmed live receive audio on one radio and improved clarity with
these buffering, gain and EQ settings. This is subjective listening validation;
other boards and exhaustive Phase 1/2 live coverage remain unverified. The DownUnder console uses native serial status rather than mirroring the radio
screen. Interface refinement remains in progress in the draft pull request.

## Host checks

```sh
python -m unittest discover -s tools/web-control -p test_server.py
node tools/web-control/voice-packets.test.mjs
```

Optional `VOICE_STREAM_WIRE_VECTORS` points to the synthetic wire vectors generated
by `voiceStreamWireTest`; it enables the 50-frame wire-to-payload comparison.
No received audio recordings or user codeplugs are included.

## Trunked call status

The console reads the existing `p25_trunk` serial view for RFSS/site identity,
WACN/system, talkgroup and source unit ID. It labels call identifiers as current
while following voice, and as the last followed call on the control channel.
Unknown source IDs remain blank; individual calls show a target unit instead of
calling it a talkgroup. Searching and inactive states suppress stale call IDs.
No new firmware or registration/transmission is required.

Optional local `site-names.json` maps decimal `wacn:sysid:rfss:site` keys to site
names. The file is ignored and is not shipped. Names must match the reported
identity; the console does not infer a site from a reused frequency. Without a
match it shows the numeric RFSS/site identity. Status refresh failure retains
core radio status but marks trunked details unavailable.

The layout adapts to phone and tablet widths with compact spacing, stacked or
two-column receiver/audio cards, and a reduced control layout.
