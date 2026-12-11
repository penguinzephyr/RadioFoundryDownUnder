<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The RadioFoundry Authors -->

# Experimental VHF ACARS RX

Host tests cover framing and decoding, including filtered audio with a DC offset. Over-the-air reception is still experimental.
On-radio troubleshooting has observed a working PCM tap with no frame syncs, so successful live decoding
is not yet established.

`CONFIG_ACARS=y` requires AM and the analog PCM receive path also used by APRS RX. A board supplies
`CAP_AM_AUDIO`, `rx_am()` and an 8 kHz mono audio tap. Firmware uses the ARINC 618 VHF AM link at 2400 bit/s.
It checks odd parity and the block check sequence before adding a block to the six-message RAM inbox.
The decoder accepts blocks without a text field. Once both check bytes pass, it accepts the block
even if the trailing DEL character is lost.
The inbox shows the aircraft address, message label, and text. When listening, Home uses the same receive inbox
layout as Pager RX. Messages also lists ACARS blocks after listening is stopped. The receive strip and message
detail identify ACARS. Opening a message leaves it unread until acknowledged with OK. The inbox does not
reassemble multi-block messages.

| Preset | MHz |
|---|---:|
| Australia (default) | 131.550 |
| Australia / Japan | 131.450 |
| North America | 131.550 |
| North America alternate | 130.025 |
| Europe | 131.725 |
| Europe alternate | 131.525 |
| Europe alternate | 131.825 |

Presets cover common channels supported by the target receiver. Availability depends on location.
[Australia and North America](https://www.hoka.it/product/th_pdf/technical_handbook_for_radio_monitoring_vhf_uhf.pdf#page=25)
and [European allocations](https://www.icao.int/sites/default/files/EURNAT/Documents/EUR%20and%20Nat%20Docs/EUR%20Documents/011%20-%20EUR%20Frequency%20Management%20Manual/EUR-Doc-011-Edition-2025.pdf#page=15)
describe the regional channels. The decoder uses the [ARINC 618 frame definition](https://saemobilus.sae.org/standards/arinc618-9-618-9-air-ground-character-oriented-protocol-specification).

ACARS owns the receiver while Receive only is on. A preset change retunes it without changing the saved channel.
Turn Receive only off to give the original channel back. The core blocks transmit during reception and delays
restoring the channel if PTT is held. ACARS uses no transmit operations, cloud relay, or inbox storage in flash.

The audio decoder removes slow DC drift and resamples 8 kHz PCM to 19.2 kHz with a windowed-sinc interpolator.
It checks eight symbol timing phases. It chooses between the
1200 and 2400 Hz tone hypotheses per bit. A 1200 Hz symbol flips the previous bit and a 2400 Hz symbol repeats
it. Character sync resolves the initial bit polarity. The decoder deduplicates copies accepted by different
timing phases. Host tests use synthesized differential MSK audio to check text and no-text blocks, a lost
postamble, malformed parity and block checks, and maximum message length.
The decoder consumes the AM audio tap with the speaker switched off. The board holds the tap's receive gate open
independently of the speaker squelch setting. AM gain control still runs during reception. Hardware validation is
needed for audio amplitude, bandwidth and decode performance.

The debug link core view reports `acars.available`, `acars.state`, `acars.hz`, `acars.count`, and `acars.unread`.
The dedicated `acars` section and the on-radio **Diagnostics** screen report the following counters.
They reset when reception starts or the preset changes and stay readable after stopping. Opening or closing
Diagnostics leaves the receive session running.
The on-radio view refreshes after each second of audio received and immediately after a block is decoded.

| Key | Meaning |
|---|---|
| `acars.pcm_samples` | PCM samples delivered to the decoder. A working 8 kHz tap adds about 8,000 per second. |
| `acars.pcm_peak` | Largest absolute PCM sample since tuning, in ADC counts as delivered by the tap. |
| `acars.syncs` | Character sync matches across all eight timing phases. Noise can cause matches. |
| `acars.parity_errors`, `acars.crc_errors` | Candidate blocks rejected for odd parity or a bad block check sequence. |
| `acars.format_errors` | Candidate blocks rejected for an unexpected marker after the header or excess length. |
| `acars.decoded` | Blocks accepted into the inbox, after deduplication. |

Read the counters twice a few seconds apart while listening:

```sh
python3 tools/rfoundry_debug.py view --section acars
```

If the programming cable is not detected automatically, pass its serial port as
`--port <device>` before `view`.
