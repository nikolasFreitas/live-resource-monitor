# Live Resource Monitor

A lightweight live CPU, GPU and game-network dashboard for Windows, to help find the cause of lag.

## What it shows, and what it does not

- CPU: total busy time, busy time per logical processor, DPC time, clock speed and RAM use.
- GPU (NVIDIA only): load, VRAM use, temperature, power and power cap, clock speeds, and the reasons the GPU slows down.
- Network: ping to the router (the default gateway), to 1.1.1.1 and 8.8.8.8, and to the match server if you set one; jitter, packet loss and 95th-percentile ping; Wi-Fi signal quality and link rates; download and upload speed; TCP resends and adapter errors.
- A diagnosis, a lag check for the last 30 seconds, and an event log of readings that passed a warning or critical limit.
- It does not show FPS or frame times, and it does not read the CPU temperature.
- It keeps the last hour of readings in memory. Restarting it clears them.

## Requirements

- Windows 11. Developed and tested with Python 3.15.
- No administrator rights and no packages to install. The code uses only the Python standard library.
- GPU values need an NVIDIA card and driver. Without them, the GPU readings stay null.

## Run it

    python -m live_resource_monitor

The monitor prints its address (http://127.0.0.1:8765 by default) and opens your browser. Press Ctrl+C to stop it.

- `--port PORT`: port to listen on (default 8765).
- `--interval-ms N`: sample interval from 250 to 1000 ms (default 500).
- `--game-server IP`: IPv4 address of the match server to ping.
- `--no-browser`: do not open the browser.
- `--config PATH`: use another limits file.
- `--demo`: show made-up data and send no pings.
- `--bind ADDRESS`: address to listen on (default 127.0.0.1). `0.0.0.0` is accepted only together with `--demo`.

## Docker: demo and tests only

A Linux container cannot read the CPU, memory, GPU, Wi-Fi or router of the Windows PC that runs it, so Docker cannot monitor your PC. The image has two jobs: show the dashboard with made-up data, and run the tests. Real monitoring is the normal Windows command above.

    docker build -t live-resource-monitor .
    docker run --rm -p 127.0.0.1:8780:8780 live-resource-monitor

Then open http://127.0.0.1:8780. The container is removed when it stops.

    docker run --rm live-resource-monitor python -m unittest discover -s tests

The tests of Windows-only code are meant for Windows. Run the full set there with `python -m unittest discover -s tests`.

## Arrange the dashboard

From 1200 px wide, the blocks can be moved and resized. Press **Edit layout** to unlock them: drag a panel by its title row or a tile by any part of it, and drag the corner mark to resize. Press **Edit layout** again to lock them again. Without a mouse, Tab to a block in edit mode, then use the arrow keys to move it one step, or Shift with the arrow keys to resize it. **Reset layout** returns to the standard arrangement. The arrangement is kept in this browser only. Below 1200 px the standard arrangement is used and the two buttons are hidden.

## Saved limits

Limits you set on the page are saved to `thresholds.json` in the project folder, or to the file given with `--config`. If that file is missing, the built-in limits are used. If it cannot be read or is not valid, the built-in limits are used too. An invalid entry for one metric keeps that metric's built-in limit. The page shows a warning when the file is unreadable, not valid, or has a bad entry.

## Optional: find the match server

`tools/find_game_server.py` looks for the IP address of the match server while a match is running. It needs an administrator terminal. It stops with a message when it is not one, and it never tries to raise its own rights.

    python tools\find_game_server.py --help

- `--process NAME`: the game's executable name, `.exe` optional. Without it, the tool uses its built-in default.
- `--seconds N`: how long to capture, from 3 to 120 seconds (default 10).
- The exit codes are listed in the `--help` text.

It reads only the IPv4 and UDP headers of packets, keeps no payload bytes, writes nothing to disk and sends no packets. **Live capture has not been tested.** Windows Firewall can hide inbound packets, so a count of 0 does not prove the server is silent. Some anti-cheat systems dislike packet-capture tools, so using this tool is your choice.

## Privacy and security

- The monitor listens on 127.0.0.1 only, unless you use `--bind 0.0.0.0` together with `--demo`. It checks the Host header on every request and the Origin header on the live connection, which blocks DNS rebinding and other websites from reading the live data.
- It never reads the Wi-Fi network name (SSID), the access point address (BSSID), any MAC address or any Wi-Fi profile name.
- The only traffic it sends to other hosts is ping (ICMP echo) to your default gateway, to 1.1.1.1 and 8.8.8.8, and to the match server if you set one. Demo mode sends nothing.
- The page loads nothing from outside the monitor. Its Content-Security-Policy blocks external resources.
- The Docker command above publishes the port on 127.0.0.1 only.
- The monitor writes only the limits file. The page may keep viewer choices, such as the block layout, in the browser's local storage.

For people and AI assistants planning changes, see [harness/architecture/index.md](harness/architecture/index.md).

## Third-party code

The dashboard uses GridStack 14.1.0 to move and resize its blocks. It is bundled unchanged from the npm package under the MIT License, in `live_resource_monitor/static/vendor/gridstack/`. The license text is in `live_resource_monitor/static/vendor/gridstack/LICENSE`.

## License

No license has been chosen yet.
