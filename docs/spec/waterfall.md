<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The RadioFoundry Authors -->

# RSSI waterfall

`CONFIG_WATERFALL=y` requires FM and a board receiver with RSSI status. The Custom Tools waterfall plots one
signal strength value per tuned frequency. It uses the receiver's normal narrow FM bandwidth. It sweeps sequentially,
so short signals can fall between visits. The receiver bandwidth limits frequency resolution.

| Setting | Behavior |
|---|---|
| Center frequency | Starts at the selected channel or VFO frequency |
| Span | 300, 600, or 1200 kHz, with 48 bins at 6.25, 12.5, or 25 kHz spacing |
| History | 32 completed sweeps, newest at the top. The endpoints label the first and last measured bins in MHz |
| Signal strength | Fixed -130 to -60 dBm display range. Brighter bins represent stronger signals |
| Timing | 30 ms between tuning a bin and sampling it in the radio tick. A row takes nominally 1.44 s plus hardware and scheduling delays |

The radio task validates every bin with the board's receive bands before tuning. It refuses to start while another
receiver owner is active, while transmitting, or while on a trunked channel. It takes the receiver exclusively and
blocks TX requests. Pause holds the current plot and retains receiver ownership. Resume starts a fresh row.
Back restores the selected channel. If PTT is held on exit, the receiver returns only after PTT is released.
The waterfall never modifies or saves a channel. History exists only while the plot screen is open.

The display consumes the latest completed sweep from the radio view. `waterfall.state`, `waterfall.row`,
`waterfall.first_hz` and `waterfall.step_hz` are in the debug link's core view. The host tests verify sweep timing,
pause, exit, invalid ranges, and suppression of RF requests. Settling time and RSSI response need hardware validation.
