<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The RadioFoundry Authors -->

# Motorola P25 talker aliases

With `CONFIG_P25_ALIAS`, the Phase 2 receiver accepts Motorola MFID 90 alias messages from
CRC-validated slot signaling. The receiver checks fragment sequencing, length, age, checksum,
printable text, and the source and group of the clear call. The displayed text is limited to
14 characters.

On hangtime, end-of-PTT, or idle following a known clear group call, the follower defers its
ordinary channel release for up to 360 ms so late fragments can complete. Audio ends at unkey.
A new call replaces the previous talker context. The last completed alias remains visible on
P25T Home after returning to the control channel until a new call or receiver session replaces it.

## Provenance

The substitution data in `core/p25/p25_motorola_lut.h` comes from
[GopherTrunk](https://github.com/MattCheramie/GopherTrunk/blob/05596a57fb67dd42bb9b036474449f4488ba8cdf/internal/radio/p25/motorola/alias.go),
licensed under Apache-2.0. GopherTrunk describes the data as recovered through
behavioral validation. The license is in [Apache-2.0](../../LICENSES/Apache-2.0.txt).
The firmware's fragment handling is implemented in the existing receive paths.
No Trunk Recorder source or tables are included.

Host tests exercise synthetic alias fragments and CRC validation. Private RF recordings stay outside the repository.
