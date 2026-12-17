# Testing and verification

Run commands from the project root of a clone. Read "Cautions" before running anything on a PC that someone is
using.

## Windows tests
```powershell
python -m pytest tests
python -m pytest tests/test_thresholds.py -v
python -m pytest tests --cov=live_resource_monitor --cov-branch --cov-report=term-missing
python -m pytest devtools -p no:cacheprovider -q   # developer tool tests; the unit-tests hook does not run them
node --test tests/page_logic.test.js   # the chart, state and helper regions, the limits region and the throttle chips region in node (needs Node.js)
```
Where a ticket shows a `python -m unittest` command, run the pytest equivalent (`python -m pytest <folder or file>`,
`-k <name>` for one class), because the unittest command misses plain pytest functions.
Windows is the full run. On a Windows PC with `nvml.dll` and Node.js, from a terminal that is not elevated,
nothing should be skipped, except `tests/test_installer_e2e.py`, which runs only on the GitHub-hosted runner.
On a GitHub-hosted Windows runner `test_router_answers_icmp` is also skipped (see below).

```powershell
.venv\Scripts\pre-commit run --all-files --hook-stage pre-push
```
The pre-push stage runs ruff, mypy (hook `mypy`), the repository guard (hook `repo-guard-push`) and the unit suite
(hook `unit-tests`). mypy is not part of the unit tests: it runs at pre-push, and CI's checks job runs it too.
A `# noqa` names its rule code and gives its reason on the same line: `# noqa: E402 - <reason>`.
Each module in `[[tool.mypy.overrides]]` in `pyproject.toml` has a comment that gives the reason mypy skips it.

| Module | Covers | What it touches for real | Off Windows |
|---|---|---|---|
| `tests/test_thresholds.py` | Limits, file handling, engine, `GuardTest` | Temporary folders | All runs |
| `tests/test_store_diagnosis.py` | `TtlStore`, lag rules | Nothing | All runs |
| `tests/test_server.py` | HTTP, library routes, the stop request, WebSocket, app, replay, address rules | Loopback sockets on free ports, temporary folders, fake collectors | All runs |
| `tests/test_vendor.py` | The bundled library is unchanged | Reads the three files | All runs |
| `tests/test_layout_script.py` | `LayoutRegistryTest`: block lists against the markup. `LayoutScriptTest`: [the layout script check](#the-layout-script-check) | The latter runs `node` | `LayoutRegistryTest` runs. **`LayoutScriptTest` needs Node.js: skipped without it**, on any system |
| `tests/test_page_logic.py` | `PageLogicTest`: the chart, state and helper regions, the limits region and the throttle chips region of the page, run in node by `tests/page_logic.test.js`. `PageLogicMarkerTest`: the limits markers in the page, and that the page claims no node check. `StopControlsTest`: the stop controls in the markup | The former runs `node` | `PageLogicMarkerTest` and `StopControlsTest` run. **`PageLogicTest` needs Node.js: skipped without it** (reason `needs node`), on any system |
| `tests/test_demo.py` | Demo data and pings, no-I/O and portable core, bind rules, `hello`, saved limits, `SIGTERM`, the stop from the page (the port closes after it) and its refusals on a real process (no or a foreign `Origin`, a body, `GET`; the monitor keeps running), page text | Starts demo processes on free ports | One real-collector comparison is skipped (on Windows it reads collectors without pinging) |
| `tests/test_netmon.py` | Ping statistics, collector logic | `LiveNetmonTests` reads counters and **pings** the default gateway, `127.0.0.1` (loopback), `1.1.1.1`, `8.8.8.8` and `192.0.2.1` | Whole module skipped |
| `tests/test_cpu_gpu.py` | CPU and GPU maths and readers | Live CPU reads; live GPU reads if `nvml.dll` exists | CPU classes and `LiveGpuTests` skipped; pure GPU logic runs |
| `tests/test_find_game_server.py` | Finder logic | Process list, an own UDP socket, local address lookup, runs the script without capture | `LiveWin32Tests`, `CaptureTests` and the not-elevated test skipped |
| `tests/test_architecture.py` | Each module has a layer; imports follow [code structure](code-structure.md) | Reads source files | All runs |
| `tests/test_policy.py` | Imports, environment reads, page rules (C1, C10) | Reads source and page files | All runs |
| `tests/test_launcher.py` | `monitor.cmd`: options passed on, exit codes, which Python it starts, the import path it sets, same-named files in the current folder not run, no variables left in the caller's window, the demo server answers, LF and CRLF copies, a folder path with a space, `&` and parentheses, a `!` in the folder path under `/v:on` | Runs `monitor.cmd` and copies of it with `--help` or an unknown option, from temporary folders; one test starts the demo server on a free port (never 8765) and stops its process tree | Whole module skipped |
| `tests/test_installer.py` | `install.cmd`: create, replace and remove, default, `/desktop` and `/remove` runs, a partial result, `/?`, options and exit codes, the Python check, LF and CRLF copies, a folder path with a space, `&` and parentheses, a character the code page cannot store, a moved copy, a project at a drive root (`LRM_HOME` set to a drive root in the copy), the link type (its command with `/v:off`, `/remove` for another copy's link, `/dir` never touching it), a `!` in the folder path under `/v:on`, command files in the current folder not run, forbidden words, the guard and the runner gate | Copies of `install.cmd` run with `/dir` or with no folder option; in each copy the Start menu and Desktop lookups are replaced by temporary folders, which stay empty unless the test uses them; the real file is refused. Starts Windows PowerShell and reads shortcuts back; the link type goes to a throwaway key `HKCU\Software\lrm-test-<hex>`, never to `Classes`, which the test deletes; a `/dir` run must leave it absent; never starts `monitor.cmd` | Whole module skipped |
| `tests/test_installer_e2e.py` | The real `install.cmd`: the Start menu shortcut, `/desktop`, replace, `/remove`, the shortcut starts the monitor, a project at a drive root (e4 with `/dir`: the link type stays absent), the start link `live-resource-monitor:start` (e5: its registry values; it starts the monitor through Windows, and `POST /stop` stops it) | Writes the runner user's real Start menu and Desktop shortcuts and the link type key `HKCU\Software\Classes\live-resource-monitor`, which each test that runs without `/dir` claims (it fails if the key existed) and removes; removes the shortcuts it made, starts the monitor on 8765 and stops it, uses `subst`; runs only when `RUNNER_ENVIRONMENT=github-hosted` and `LRM_REAL_SHELL_FOLDERS=1`, which CI sets on `windows-latest` | Whole module skipped (`needs Windows:`); on Windows it skips too, except on the GitHub-hosted runner |

- A test that needs Windows is skipped elsewhere with a reason that starts `needs Windows:`. The reason for
  `LayoutScriptTest` is `needs node`. Do not skip or loosen a test because it fails.
- `LiveGpuTests` is also skipped on Windows without `nvml.dll`; the not-elevated finder test in an elevated
  terminal.
- `LiveNetmonTests.test_router_answers_icmp` is skipped when the environment variable `RUNNER_ENVIRONMENT` is
  `github-hosted`, with a reason that starts `needs ICMP to the router:` and says GitHub-hosted runners block
  ICMP. GitHub sets it on its own runners (`self-hosted` on others), so the test still runs on a PC and on
  self-hosted runners. `test_loopback_answers_icmp` pings `127.0.0.1` through `IcmpEcho` and is never skipped
  for this reason, so CI still runs the real ICMP code.
- Several tests check timing (GPU stall and hang, replay stall under 50 ms, `net.sample()` under 20 ms, the
  `SIGTERM` stop under 2 s). On a busy PC, rerun on a quiet one before deciding that code broke.
- Live network tests need a default route and a router that answers ping, which GitHub-hosted runners do not allow.

Syntax check of the page's own script (needs Node.js, a development aid only; no output means it parses):
```powershell
$js = "$env:TEMP\lrm-page.js"
python -c "import pathlib,re,sys; page=pathlib.Path('live_resource_monitor/static/index.html').read_text(encoding='utf-8'); pathlib.Path(sys.argv[1]).write_text(re.search(r'<script>(.*?)</script>', page, re.S).group(1), encoding='utf-8')" $js
node --check $js
```

## The layout script check
`LayoutScriptTest` runs `tests/layout_script_check.js` in node: block limits, what is read and stored, and the
notice. By hand it prints one line per check:
```powershell
node tests/layout_script_check.js live_resource_monitor/static/index.html live_resource_monitor/static/vendor/gridstack/gridstack-all.js
```
- It cuts the page script from `// BEGIN layout pure` to the load-time call, plus the one-line helpers `$`,
  `loadLS` and `saveLS`. Keep those forms; stub there any new page function the layout code calls.
- It has its own copy of the block lists and expects 21 blocks.
- Its stub has no real layout, so dragging, drawn sizes and CSS are browser checks. `tests/page_logic.test.js` runs
  the chart, state and helper regions, the limits region and the throttle chips region (see the Windows tests table), and the rest of the page script is checked by syntax and in a browser.

## Container tests
Needs Docker with Linux containers; the build installs pytest from PyPI. The image holds a copy of the code: **rebuild after every change**.
```powershell
docker build -t live-resource-monitor .
docker run --rm live-resource-monitor python -m pytest tests -p no:cacheprovider
docker run --rm live-resource-monitor python -m pytest tests -rs -p no:cacheprovider
```
The runs must end with no failures or errors. Skips are expected; `-rs` shows each reason. The Linux run never replaces
the Windows run: CPU maths, the `netmon` logic, the Windows queries, `monitor.cmd` and `install.cmd` are not checked
there. The image has no Node.js, so `LayoutScriptTest` and `PageLogicTest` are skipped in it too.

To check the health check and a clean stop without publishing a port:
```powershell
docker run -d --name lrm-health live-resource-monitor
docker inspect --format "{{.State.Health.Status}}" lrm-health
docker stop lrm-health
docker inspect --format "{{.State.ExitCode}}" lrm-health
docker rm lrm-health
```
The status starts as `starting` and should turn `healthy` after the first check (about 10 s); repeat the line.
The exit code should be 0.
CI runs the build, the container tests (with `-v -rs -p no:cacheprovider`) and this check as the `docker` job in
`.github/workflows/ci.yml`. It reads the health status and whether the container is running every 5 s, at most
12 times, and fails at once on `unhealthy` or a stopped container. The container must exit with code 0 after the
stop. The job prints the container log when the health or stop step fails.

## Demo mode for UI checks
```powershell
python -m live_resource_monitor --demo --no-browser --port 0
```
Open the printed URL; stop with Ctrl+C. Data is made up, nothing is sent and limit edits are not saved. An event
should appear within 30 s, and at least three metrics should have events within 120 s (`DemoScenarioTest` checks
this on a simulated clock). Between 73 and 76 s of each 120 s cycle it reports lost pings, so lost marks appear.
The demo cannot prove anything about real collectors, and it hardly exercises `null` paths
([limits of the demo](overview.md#demo-mode)).

## Browser checklist
Run it with agent-browser ([how](assistant-setup.md#manual-browser-checks)), in a visible window. A hidden or
background pane slows animation frames and delays events, which looks like a bug or a slow page.

| Check | Passes when |
|---|---|
| 1920x950 (any window at least 1800 px wide and 950 px high) | In the default layout (Reset first) the toolbar, the tiles, latency, lag check and events show in the first screen; lower charts may need scrolling (table and footer lower still), with and without the demo badge |
| 1536x760 | Smaller windows may need scrolling to reach those blocks. Passes when no block is cut off or overlaps another and scrolling reaches all of them |
| 2560x1378 | Default layout after Reset: 12 tiles in one row, toolbar on one line, latency beside lag check and events, then two charts per row; no sideways scroll; no empty band beside a panel |
| Text | With the demo, no tile value or tile name is cut off at 1536, 1800, 1920 and 2560 px wide |
| About 1280, 800 and 375 px wide | No sideways page scroll; no clipped or overlapping controls; dialog and popovers stay on screen; at 1280, six tiles per row by default |
| Chart legends | At 375, 800, 1000 and 1280 px wide, no legend item overlaps another, in any panel |
| Limits editor | At 800 and 1280 px wide, values such as `100`, `150` and `none` are not cut off in the number fields |
| Light and dark | Switch the emulated system colour scheme: page, canvas, edit outlines and resize marks follow |
| Console | No errors or CSP violations while running (a stopped server causes expected connection messages) |
| Network | Requests go only to the monitor's own host and port (page, two library files, WebSocket); **no external request** |
| Reconnect | End the process without the page: close its console window or kill it. The status shows `Reconnecting`; start it again on the same port: `Live` without reload, no duplicate samples. Ctrl+C and the Stop button give `Stopped` instead, and it stays through the failed retries until a new connection opens |
| Stop | The Stop monitor button shows only when the monitor listens on 127.0.0.1, and is disabled until connected. The dialog opens with Cancel focused. After Stop: the status shows `Stopped` with the note; the process prints `Stopped from the page.`, exits with code 0, and a window started by a shortcut or double-click closes. Automated: the process part (`tests/test_demo.py`); the status and the window stay manual |
| Start link | After `install.cmd`, the link in the note asks the browser first, then starts the monitor without a new browser tab, and the page goes `Live`. The link shows only when the monitor can be stopped from the page (not in the Docker demo). Automated on the GitHub-hosted runner only: the registry values, and that Windows starts the monitor from the link (e5); the browser's prompt and the page going `Live` stay manual |
| Data | `null` shows `-` and breaks lines; lost pings show marks; spikes stay visible in the 60 min window |
| Layout locked | After a load nothing can be moved or resized, no resize marks show and blocks add no tab stops |
| Layout editing | Drag by title row or tile, resize down to the minimum; buttons and charts never start a drag; the popover closes; charts stay sharp and the shared cursor stays accurate after a move, also while paused |
| Layout keyboard | In edit mode Tab reaches blocks with a visible ring; arrows move, Shift+arrows resize, also at minimum size |
| Layout saved | Changes survive a reload, minimum sizes and very tall blocks too; Reset restores at once; below 1200 px the CSS layout shows without layout buttons; widening restores the saved layout, repeatedly, with one of each block |
| Wide layout, narrow window | Save a change at 1800 px or wider, then view at 1536 px: tiles stay on top, nothing overlaps; widening again shows the saved layout |
| Layout notice | With `Storage.prototype.setItem` made to throw in the console, the next change shows `Layout not saved` under the buttons without moving the toolbar; Reset clears it |
| No library | With the two library requests blocked, the CSS layout works, both buttons stay hidden and no script error occurs |
| CPU threads | One bar per logical processor (8 in the demo) |
| Controls | Window, refresh, pause, shared cursor by pointer and arrow keys, Escape |
| Limits | Lines match the config; pins match events; a row click pauses and moves the cursor; invalid input cannot be saved; reset needs two clicks |
| Sound | With sound on, new events still beep after a limit change; a replay itself is silent |
| Info | Each button works with mouse, Enter and Space; Escape closes and returns focus |
| Demo badge | Shown with a demo server, absent with a real one, also after reconnecting between them |
| Speed (full hour) | `window.liveResourceMonitor.renderNow()` median within goal G8 |

Expected: from 1200 px the toolbar's controls share the title's row where they fit. The toolbar may wrap to two or three lines (three around 1200 px). Judge the fit with the layout locked.

`window.liveResourceMonitor.layout()` shows what the grid holds. To test a full hour quickly, feed samples in
ascending time order through `window.liveResourceMonitor.ingest(sample)`. A first sample far older than the held
ones clears them, as a clock change would. No hook times pointer repaint. A hidden pane can also delay layout
changes at breakpoints.

## Overhead budget
The budget is goal G1 in [objectives](objectives.md#goals). No test enforces it. To check it:
1. Run the real monitor with the default interval and one page open, on a quiet PC.
2. Over about 5 minutes, divide the process's CPU time by elapsed time times the logical processor count.
3. Read its working set with a full hour stored (`/healthz` shows `samples`), also while a new client connects.
4. Check that sample spacing stays near the interval and that no section is unexpectedly `null`.

Say which of these you did not do. Demo mode does not measure the cost of real collectors.

## Document checks
```powershell
python devtools/harness_check.py
```
Run from the project root. Exit 0 with no output on stdout means no finding; notes go to stderr; each finding prints
`<file>:<line>: <rule> <reason>` on stdout. Rule K runs only on a pull request (`GITHUB_BASE_REF` set): a deleted
`requirements.md` removes every id, and the checkout needs `fetch-depth: 0`.
The `checks` job of CI runs it as the step `Harness check`, after the developer tool tests. Its rules, one line each:
- A. Line limits: `index.md` 110 lines; `limits.md`, `protocol.md`, `modules.md`, `data-sources.md`, `testing.md` and `devtools.md` 220; every other document of the set 160; `index.md` must have a document map with links.
- B. Internal ids: a ticket prefix followed by a digit, and the decision-log word in capitals, are findings on any line.
- C. A backticked path with a slash exists from the project root; a glob matches a file; a token ending in a slash is a folder.
- D. A link to a repository file, inline or a `[label]: target` definition, resolves with the same case, and its `#anchor` is a heading of that file; a link with a scheme is not fetched.
- E. `AGENTS.md` has at most 15 lines and links `assistant-setup.md` once that page exists; `CLAUDE.md` has the line `@AGENTS.md`.
- F. The spec form `spec.yml` (in `.github/ISSUE_TEMPLATE`) has its 13 `id` values in order; an empty form fails.
- G. The pull request template `pull_request_template.md` (in `.github`) has its five reviewer lines.
- H. Each requirement of `requirements-mcp.txt` and `requirements-e2e.txt` has `==` and a `--hash=sha256:` option.
- I. `requirements.md`: each row of a requirement table, and each row whose first cell is an id (bare, any case), has five cells, a unique valid id, and a status, source and verification that match; a row, or a table header, that names an id anywhere without being one of those rows is a finding; a decorated id is a finding; a line right after a table's rows that does not start with `|` or heads another table, a `|` line after a blank line that ended a table, and a line with an unescaped bar outside backticks that does not start with `|` are findings; a backtick fence with a backtick in its info string is not a fence.
- J. `decisions.md` and `decisions-2.md`: a `## ` heading that starts with D and a digit must be `## D<n>. <title>` (n from 1, no leading zero); decision numbers count up from D1; a line that only looks like a Status line (`status: done`, `  Status: built`) is a finding; a `Status:` line, if present, starts its line, is last in its record, and reads `built`, `decided, not built` or `superseded by D<n>`.
- K. On a pull request (`GITHUB_BASE_REF` set): `origin/<base>` is listed with `git ls-tree`, and a failed git call is a finding; a base id may not vanish (a deleted `requirements.md` removes every id); a changed statement, pointer or closing status needs more top-level dated bullets (`- YYYY-MM-DD`, a real date) under its heading in `requirements-history.md` than the base has.

The rules and their limits are in [developer tools](devtools.md).

## Cautions
- Live tests send a few pings. That is expected; say so when you run them.
- Run no load or stress tests, above all while a game is running.
- A monitor may already run on port 8765. Use `--port 0` or another free port. Do not stop processes or containers
  that are not yours.
- A running monitor reads the page and library files at every request, so saving them changes it at once, while
  changed Python code needs a restart. If one runs from your folder, edit a copy and replace the file in one step.
- Running the real monitor without `--config` uses the user's `thresholds.json`: editing limits in that page
  changes it. Pass `--config` with a temporary path.
- Never run the finder's capture or elevate on the user's behalf.
- Run `install.cmd` only with `/dir` and a temporary folder, unless the user asks for the real shortcuts. Never set
  `LRM_REAL_SHELL_FOLDERS` on a PC. With `/dir` the link type is not changed. Without it, `install.cmd` registers the
  link type under `HKCU\Software\Classes`, and `install.cmd /remove` deletes it only if it starts this copy's
  `monitor.cmd`.
- Set `PYTHONDONTWRITEBYTECODE=1` if the folder should stay free of `__pycache__`.

## Never verified
- **Live packet capture by `tools/find_game_server.py`.** Only a fake raw socket was used. Whether real packets
  arrive as parsed, in both directions, is unknown; so is anti-cheat reaction. The firewall note it prints is
  also unconfirmed.
- **A real console Ctrl+C.** Only a simulated interrupt was tried.
- **`monitor.cmd` started by double-click**, and the "Terminate batch job (Y/N)?" prompt after Ctrl+C. No test
  can do either; they must be checked by hand.
- **Closing the shortcut's console window, and a click on a shortcut in a user's own Start menu or Desktop.**
  `tests/test_installer_e2e.py` makes, starts and removes the real shortcuts only on the GitHub-hosted runner, where
  it starts the shortcut with `Start-Process` and stops the monitor by its process ids; on a PC these must be checked
  by hand.
- **The Start link opened by a real browser** (`live-resource-monitor:start`): the browser's prompt and click on the
  link, and a shortcut's console window closing on Stop. On the GitHub-hosted runner, `tests/test_installer_e2e.py`
  (e5) checks the registry values, starts the link with `Start-Process` as a browser would, and stops the monitor
  with `POST /stop`. On a PC, check the link by hand.
- A GPU driver call that truly hangs (only simulated).

Do not report these as working. If you verify one, update this list.
