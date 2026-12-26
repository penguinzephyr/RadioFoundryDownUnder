<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The RadioFoundry Authors -->

# Motorola P25 talker aliases

With `CONFIG_P25_ALIAS`, the receiver accepts Motorola MFID 90 alias fragments on Phase 1
link control and Phase 2 MAC signaling. The existing standard MFID A4 decoder remains
available. Names appear through the existing P25 Home layouts and last-heard view.

The receiver checks fragment sequence, bounds, age, CRC-16/GSM, printable text and
the current source and talkgroup before publishing a name. The supported display
length is 14 characters. Phase 1 alias terminators are collected until the sequence
completes or signal is lost. Phase 2 requires the alias to arrive while the matching
call is still active. A site that sends aliases after the receiver has returned to
the control channel may not show them.

## Provenance

The substitution data in `core/p25/p25_motorola_lut.h` comes from
[GopherTrunk](https://github.com/MattCheramie/GopherTrunk/blob/05596a57fb67dd42bb9b036474449f4488ba8cdf/internal/radio/p25/motorola/alias.go),
licensed under Apache-2.0. GopherTrunk describes the data as recovered through
behavioral validation. The license is in [Apache-2.0](../../LICENSES/Apache-2.0.txt).
The firmware's fragment handling is implemented in the existing receive paths.
No Trunk Recorder source or tables are included.

Host tests exercise synthetic Phase 1 and Phase 2 fragments and CRC validation.
Live Motorola system compatibility and on-radio resource usage remain unverified.
