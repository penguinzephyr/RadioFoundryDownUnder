<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The RadioFoundry Authors -->

# Motorola P25 talker aliases

With `CONFIG_P25_ALIAS`, the Phase 2 receiver accepts Motorola MFID 90 alias messages from
CRC-validated slot signaling. The receiver checks fragment sequencing, length, age, checksum,
printable text, and the source and group of the clear call. The displayed text is limited to
14 characters.

The saved P25 talker alias setting defaults to off. With the setting on, audio still ends
at unkey. The follower returns to the control channel when a matching alias has been
validated or when 360 ms has passed after unkey, whichever happens first.
A new call replaces the previous talker context. The last completed alias remains visible on
P25T Home after returning to the control channel until a new call or receiver session replaces it.
The receiver also keeps four validated aliases in RAM, keyed by WACN, system ID, and source unit ID.
A later clear call from the same unit can show the saved alias as soon as its source is known.
Rebooting clears the cache.

## Provenance

The substitution data in `core/p25/p25_motorola_lut.h` comes from
[GopherTrunk](https://github.com/MattCheramie/GopherTrunk/blob/05596a57fb67dd42bb9b036474449f4488ba8cdf/internal/radio/p25/motorola/alias.go),
licensed under Apache-2.0. GopherTrunk describes the data as recovered through
behavioral validation. The license is in [Apache-2.0](../../LICENSES/Apache-2.0.txt).
The firmware's fragment handling is implemented in the existing receive paths.
No Trunk Recorder source or tables are included.

Host tests exercise synthetic alias fragments and CRC validation. Private RF recordings stay outside the repository.
