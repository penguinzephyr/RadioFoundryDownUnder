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

Opening `p25t_dashboard.html` directly in a browser also starts its built-in synthetic demo.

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
