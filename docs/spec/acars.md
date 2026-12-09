<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The RadioFoundry Authors -->

# Experimental VHF ACARS RX

`CONFIG_ACARS=y` requires AM and the analog PCM receive path also used by APRS RX. A board supplies
`CAP_AM_AUDIO`, `rx_am()` and an 8 kHz mono audio tap. Firmware uses the ARINC 618 VHF AM link at 2400 bit/s.
It checks odd parity and the block check sequence before adding a text block to the six-message RAM inbox.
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

The audio decoder resamples 8 kHz PCM to 9.6 kHz and checks four symbol timing phases. It chooses between the
1200 and 2400 Hz tone hypotheses per bit and deduplicates copies accepted by different timing phases. Host tests
use synthesized audio to check accepted messages, malformed parity and block checks, and maximum message length.
The decoder consumes the AM audio tap with the speaker switched off. The board holds the tap's receive gate open
independently of the speaker squelch setting. AM gain control still runs during reception. Hardware validation is
needed for audio amplitude, bandwidth and decode performance.

The debug link core view reports `acars.available`, `acars.state`, `acars.hz`, `acars.count`, and `acars.unread`.
