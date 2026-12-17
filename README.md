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
- No administrator rights, and no packages to install for the monitor. The monitor uses only the Python standard library.
- GPU values need an NVIDIA card and driver. Without them, the GPU readings stay null.

## Run it

    .\monitor.cmd
    .\monitor.cmd --demo
    .\monitor.cmd --port 8000 --no-browser

`monitor.cmd` starts the monitor from any folder and passes every option on. In File Explorer, double-click
`monitor.cmd`. In Command Prompt, `monitor` is enough in the project folder. The launcher needs Python 3.11 or newer.
After Ctrl+C, Windows may ask "Terminate batch job (Y/N)?": either answer is fine, because the monitor has already
stopped.

Without the launcher, from the project folder:

    python -m live_resource_monitor

The monitor prints its address (http://127.0.0.1:8765 by default) and opens your browser. To stop it, press **Stop monitor** on the page, or press Ctrl+C in its console window.

- `--port PORT`: port to listen on (default 8765).
- `--interval-ms N`: sample interval from 250 to 1000 ms (default 500).
- `--game-server IP`: IPv4 address of the match server to ping.
- `--no-browser`: do not open the browser.
- `--config PATH`: use another limits file.
- `--demo`: show made-up data and send no pings.
- `--bind ADDRESS`: address to listen on (default 127.0.0.1). `0.0.0.0` is accepted only together with `--demo`.

### Install a shortcut

Run `install.cmd` once in the project folder to add a Start menu shortcut for the monitor. `install.cmd /desktop` also
adds one on the Desktop, and `install.cmd /remove` removes them. The shortcuts start `monitor.cmd` in this folder, so
keep the folder where it is. The installer needs Python 3.11 or newer. It needs no administrator rights. Besides the
shortcuts, it registers the link type behind the page's Start it again link. `install.cmd /remove` removes the link only
when it starts this folder's `monitor.cmd`. `install.cmd /?` shows the options. `/dir FOLDER` changes only where the
shortcuts go and never the link type, with or without `/remove`. Only the monitor's own page can stop it from a browser;
programs on this PC can stop it too. Any web page can try to open the Start it again link, and your browser asks before
it starts the monitor. That link always starts the monitor on port 8765 with the default settings; run `monitor.cmd`
yourself to pass other options. The shortcut opens a console window that shows the monitor. As with `monitor.cmd`, the
monitor opens your browser. Closing that window stops
the monitor. If the folder path has a character that Windows cannot store in a shortcut, the installer exits with code 1
and writes nothing: move the folder and run the installer again. If one shortcut cannot be written or removed after
another one was, the installer names the one that failed, lists those it already made or removed, and exits with code 1.

## Docker: demo and tests only

A Linux container cannot read the CPU, memory, GPU, Wi-Fi or router of the Windows PC that runs it, so Docker cannot monitor your PC. The image has two jobs: show the dashboard with made-up data, and run the tests. Real monitoring is the normal Windows command above.

    docker build -t live-resource-monitor .
    docker run --rm -p 127.0.0.1:8780:8780 live-resource-monitor

Then open http://127.0.0.1:8780. The container is removed when it stops.

    docker run --rm live-resource-monitor python -m pytest tests -p no:cacheprovider

The build installs pytest from PyPI, so it needs internet access. The tests of Windows-only code are meant for Windows.
Run the full set there with `python -m pytest tests`.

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

## Developer setup

Running the monitor needs no setup. These steps are for running the tests and the commit and push checks. You need
Python 3.15, the version the monitor is developed with (the hook tools need 3.11 or newer), and git on PATH. Node.js is
not needed. From the project root, in PowerShell:

    py -3 -m venv .venv
    .venv\Scripts\python -m pip install -r requirements-dev.txt
    .venv\Scripts\pre-commit install --hook-type pre-commit --hook-type pre-push

Every commit runs ruff, the repository guard and a gitleaks secret check, and every push also runs ruff, mypy, the
repository guard and the unit tests. The first use of each hook downloads its environment, so it needs the internet. A
fresh clone needs the install commands again. The repository guard also reads an optional file `.lrm-denylist.txt` in
your home folder, one regular expression per line for personal names; without it that check is off and a warning prints.
A push is refused when an outgoing commit's author or committer e-mail is not a GitHub no-reply address. Before a push,
you can run the pre-push checks, ruff, mypy, the repository guard and the unit tests:

    .venv\Scripts\pre-commit run --all-files --hook-stage pre-push

mypy, the type check, is pre-push only: it does not run at commit. To run it alone:

    .venv\Scripts\pre-commit run mypy --all-files --hook-stage pre-push

Hooks can be skipped with `--no-verify`.

The gitleaks check runs at commit time, not at push time, so the push command above does not run it. To run it by
hand, use `.venv\Scripts\pre-commit run gitleaks --all-files`; it checks staged changes. It refuses a commit that adds a
secret, such as a key or token, and the output hides the secret's value. The first run needs Go, which the hook sets up
itself: it downloads Go and builds gitleaks, which takes several hundred MB of disk in pre-commit's cache and Go's build
cache. It has run on Windows 11 without errors. If the hook cannot run, set `$env:SKIP='gitleaks'` in PowerShell, make
the commit, then run `Remove-Item Env:SKIP`. A later CI secret scan will be the second check.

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
