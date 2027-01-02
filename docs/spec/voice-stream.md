<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The RadioFoundry Authors -->
<!-- Copyright (c) 2027 Rodney Grech -->

# Clear voice frames on the host link

`CONFIG_VOICE_STREAM` exports selected, clear P25 receive frames through the existing
debug link AIR command. It is off by default. It does not change channels, start an
air-interface session, key the transmitter, or change speaker playback.

The Phase 1 hook runs after the call engine permits playback and the received
algorithm identifier confirms a clear call. A late entry waits for that identifier.
The Phase 2 hook runs
after the call's destination and clear status are known and its playback begins.
Encrypted and unselected calls do not enter the queue.

## Transport

AIR operations extend [debuglink.md](debuglink.md), section 3.28. Each request is one
operation byte; the normal reply status byte precedes the payload below.

| Operation | Request | Reply payload |
|---|---|---|
| 13 VOICE_START | none | none; discard queued frames and enable export |
| 14 VOICE_READ | none | dropped u32, count u8, count records |
| 15 VOICE_STOP | none | none; disable export and discard queued frames |

The DMR-over-air debug link refuses these operations. They answer unavailable when
the feature is off. Integers are little endian. A record is 19 bytes:

| Offset | Bytes | Meaning |
|---|---|---|
| 0 | 4 | Monotonic frame sequence, including frames dropped because the queue was full |
| 4 | 2 | Call sequence, incremented at each selected call's playback start |
| 6 | 1 | Format: 1 full-rate IMBE payload, 2 half-rate AMBE with FEC |
| 7 | 1 | Error information from the receiver |
| 8 | 11 | Frame bytes: 11 for IMBE, 9 for AMBE followed by two zero bytes |

IMBE bytes and its packed error byte are those in [p25.md](p25.md), section 5.
AMBE frames have the 72-bit DMR interleave described in
`core/dmr/ambe/ambeFec.h`, after the Phase 2 burst mapping. Each frame represents
20 ms. IMBE error information is the packed `IMBE_ERRS` value; AMBE's is the count
of corrected bits, or 7 for a failed C0 codeword.

## Queue and playback

The provider task is the sole producer and the debug task the sole consumer. The
64-record ring costs 1,216 bytes plus counters. Producer publication and consumer
release use acquire/release atomics. A full queue drops the new frame, increments
the drop counter and advances the sequence. Export never blocks reception.

The host should poll about every 80 ms and suspend full-screen captures while
listening. It inserts decoder erasures for sequence gaps, resets decoder history
at a new call or format, and maintains a short audio jitter buffer. A queue is not
a recording: it drains on read and discards on stop. The dropped counter is
cumulative since boot. The host stops export when listening ends.

The browser decoder is a separate host component, not linked into firmware.
It requires independent wire-format and playback validation.
