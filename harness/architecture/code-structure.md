# Code structure

How the code is layered and what a change must keep. The project requires clear layers, separate concerns, one job
for each unit, and behaviour that can be swapped where it varies. File by file: [modules](modules.md). How the parts
connect at run time: [overview](overview.md). These rules shape the code. They do not replace or loosen
[constraints](constraints.md); where the two meet, the constraint wins.

The layers follow clean architecture, sized for a standard-library program and one page with no build step. A layer
is a group of files, or of page script sections, not a folder. [Known deviations](#known-deviations) lists where the
code does not comply.

## Why
- Rules that need no Windows, network or screen can be tested anywhere with plain values.
- A data source or delivery part can be replaced, as the demo and the test fakes do, without touching the rules.
- Light on purpose: no new folders, frameworks or class hierarchies, and the monitor stays standard library only.

## Python layers
File names are in `live_resource_monitor/`.

| Layer | Job | Modules today | May import from this package |
|---|---|---|---|
| Domain | What readings, limits and findings mean | `__init__.py` (empty), `addresses.py`, `diagnosis.py`, `thresholds.py` | Domain |
| Application | What the running monitor does with them: sampling, history, replay, page messages | `store.py`; also the `MonitorApp` class, still in `app.py` (K1) | Domain, Application |
| Adapters | One link to the outside each: a data source, its demo stand-in, or delivery to the page | Sources: `cpu.py`, `gpu.py`, `netmon.py`, `demo.py`. Delivery: `server.py` | Domain |
| Entry | Command line, process setup, and the place that picks and connects the parts | `__main__.py`, `app.py` | Any layer |

`tools/find_game_server.py` is a separate program. It and the package do not import each other. Code in `tests/` may
import anything.

`devtools/` holds developer checks that never run in the monitor. They and the package do not import each other, and
`tests/test_architecture.py` does not read them; A13 and A17 still apply.

## Layer rules
- **A1.** Imports follow the table. So Application and Adapters do not import each other, only Entry imports an
  Entry module, and no adapter imports another adapter.
- **A2.** Domain imports only pure standard modules (the list is in `tests/test_architecture.py`). It opens no file,
  socket or thread and reads no clock: a time is an argument or comes in the data.
- **A3.** Application imports no `ctypes`, `winreg`, `socket` or `subprocess`.
- **A4.** A data source reports readings. It does not judge them against limits or name causes. It returns plain data
  (`dict`, `list`, `str`, numbers, `bool`, `None`), never a Windows structure or handle. Rejecting a reading that
  cannot be true is allowed; the value is then `null` (C8).
- **A5.** `server.py` handles HTTP and WebSocket and gets everything about monitoring as constructor arguments. The
  only page messages it builds are `history` (sent in chunks) and `error`.
- **A6.** Domain, Application and data sources name no HTML element, CSS class or page function. A key that the page
  uses to place something, such as a finding's `area`, is part of the message format: list it in
  [protocol](protocol.md), and let the page map it to markup.
- **A7.** `app.py` imports `cpu.py`, `gpu.py` and `netmon.py` only inside functions whose names start with `_real_`.

## Strategies
- **A8.** When the code has two or more implementations of a behaviour, or a test must replace it, the code that
  uses it receives it as a constructor argument or a parameter, and does not ask which one it got. Entry chooses
  between implementations. A default argument that names the usual one, such as a clock, is allowed.
- **A9.** One operation is a plain callable. Several operations, or a lifecycle, are an object with those methods; a
  new strategy of this kind declares them once as a `typing.Protocol` in the module that uses it. Implementations
  do not inherit from the protocol. No `abc` base classes.
- **A10.** Prefer a strategy where expansion is expected: a second implementation arrives, a test must replace the
  behaviour, or planned work names a second one (the change says which). Never for a bare guess. Variants that
  differ only in data go in a table, as limit settings do. Patching a constant or a Windows call makes no strategy.
- **A11.** Only Entry and `MonitorApp` ask whether demo mode is on: to pick the data sources, guard `--bind`, choose
  the limits file, word the startup output and set `demo` in `hello`. Domain, `store.py` and the adapters do not ask.

| What varies | Form | Implementations | Chosen today in |
|---|---|---|---|
| CPU, GPU and network sources | Objects: `info`, `sample`, `close`; network also `start`, `set_game_server` | Real collectors, demo collectors, test fakes | `MonitorApp.__init__` (K2) |
| What the server asks of the app | Callables: `hello`, `history`, `on_message`, `health`, `extra`, `on_stop` | `MonitorApp`, test functions | `MonitorApp.start` |
| Clock | A `clock` callable | `time.monotonic`, test clocks | Constructor defaults: `TtlStore`, `PingWindow`, demo collectors |

## One job each
- **A12.** A module has one job, named by the Responsibility line of its entry in [modules](modules.md), or in
  [developer tools](devtools.md) for `devtools/`. New code fits that line. If the line would need another job, put the
  code in another module of the right layer.
- **A13.** Keep deciding apart from doing. Logic that judges, calculates or converts is a function or class without
  I/O that a test calls with plain values, with no socket, thread, file or Windows.
- **A14.** A rule or constant has one definition, and others import it where the layer table allows. What two
  adapters share belongs in Domain. The page cannot import Python: [dashboard](dashboard.md) names a rule it repeats.
- **A15.** A known deviation does not grow. A change may extend a job that a listed file, class or section already
  does. It adds no new job there: new logic goes in the right layer, and the old place only calls it.

## Functions and classes
The code mixes both styles on purpose. Keep the mix; do not convert one into the other.
- **A16.** Samples, limit settings, events and findings stay plain dictionaries and lists in their message shape. Do
  not add a second, class form of them.
- **A17.** Rules and conversions that keep no state are module-level functions. A class is for state kept between
  calls or for owning a resource (a handle, thread, socket or lock). `ctypes` structures and exceptions are also
  classes.
- **A18.** Inherit only from exceptions and `ctypes` types; otherwise compose and pass parts in. State that threads
  share is private to its class and locked.

In the page the script is plain functions with state in a few named objects. No classes, no script modules and no
build step ([D16](decisions.md#d16-the-pages-own-code-is-one-hand-written-file-with-canvas-charts)).

## Page layers
`live_resource_monitor/static/index.html` stays one file. Sections are named as in the
[dashboard](dashboard.md#structure) list; each starts at a comment header.

| Layer | Script sections today | May use | Must not |
|---|---|---|---|
| Pure | bucketing; axes; line runs; sample lookup; limits pure; layout pure; in state and helpers: `isNum`, `numOrNull`, `fmt`, `fmtN`, `clampNum`, `pad2`, `timeLabel`, `tOf`, `lowerBound` | Arguments, its own constants, Pure | Use the DOM, canvas, storage, socket or timers; read the current time, `S`, `LIM`, `LAY` or `THEME` |
| State | the `S`, `LIM` and `THEME` objects; data and TTL | Pure, `nowMs` | Use the DOM, canvas or socket |
| Views | crosshair; chart object; stat tiles; throttle chips and thread bars; lag check; events; chart and stat definitions; render loop; limits editor; sound; info data and popovers; layout controller; the DOM, storage and theme helpers in state and helpers | Pure, State, other views, `send` | Create or use the WebSocket object |
| Connection | connection; server messages | All layers above | |
| Start | controls; test hooks | All layers | |

- **A19.** A section uses only what its row allows.
- **A20.** Only the connection section touches the WebSocket object. Other sections call `send`.
- **A21.** New pure logic goes between a `BEGIN` and an `END` comment line, so that a test can load it alone.

## How it is checked
`tests/test_architecture.py` checks that every module has a layer, and checks A1, A2, A3 and A7. It reads the source
and imports none of it. Its one exception is K4; it fails when an exception is no longer used. A new module goes in
the table above and in the test's map in the same change. The test cannot see imports made by name at run time, what
an object passed in does, or the page. Review covers those and every other rule.

## Review checklist
1. A new module is in the layer table and the test's map (A1 to A3, A7).
2. New rule logic can be tested with plain values (A13); on the page it sits in a marked pure part (A21).
3. Each touched module still fits its Responsibility line (in [modules](modules.md), or
   in [developer tools](devtools.md) for `devtools/`), nothing got a second definition, and no deviation grew
   (A12, A14, A15).
4. Anything that now varies is received, not chosen inside, and nothing was added on speculation (A8 to A11).
5. A new class keeps state or owns a resource, with no new inheritance; shared shapes stay plain data (A16 to A18).
6. Sources, the server, page keys and page sections keep their boundaries (A4 to A6, A19, A20).
7. A deviation that the change removes is gone from the list below, with its test exception.

## Known deviations
The code breaks, or only partly meets, the rules here, in these places. The list holds what has been found: add a row
when you find another. It does not order a rewrite. Fix a row in its own change, and remove it then.

| Id | Where | What | Rules |
|---|---|---|---|
| K1 | `app.py` | Command line, process setup, wiring and `MonitorApp` share a file. The test counts all of it as Entry, so it does not check what `MonitorApp` imports or uses | Layer table, A12 |
| K2 | `MonitorApp.__init__`, `start` | It picks the data sources by the demo flag, and builds the demo collectors and `MonitorServer` itself, so Application code depends on adapters | A1, A8 |
| K3 | `MonitorApp` | Sampling, GPU reads off the loop, lag-check cache, replay, page messages and their JSON are one class | A12 |
| K4 | `thresholds.py`: `load_config`, `save_config` | Domain reads and writes the limits file | A2 |
| K5 | `_LIMIT_AREA`, `MonitorApp._limit_finding` | Rules and wording of limit findings are in `app.py`, not Domain | Layer table, A13 |
| K6 | `netmon.py`, `cpu.py` | Pure ping statistics (with the spike threshold), counter maths and load maths sit in modules that need Windows | A12, A13 |
| K7 | `demo.py` | It repeats `netmon.py`'s window statistics, anchor addresses and ping timing, which it must not import | A14 |
| K8 | `thresholds.py`, `diagnosis.py`, `app.py`, page | The 20-ping minimum and the order of finding levels are each defined twice. The page repeats the limit value checks (`limitErrors`) and the 5 s clock step, and `dashboard.md` does not name them as repeated rules | A14 |
| K9 | Collectors | No code declares their method set; shape tests keep real and demo alike. A9 asks a declaration of new strategies only | A9 |
| K10 | Page: state and helpers; line runs; sound; server messages; events | One section mixes helpers of several layers, among them the canvas helper `labelWidth`; `drawRuns` draws on a canvas inside line runs; `bindLimits` (limits editor and event list setup) and `setFilter` are under sound; refresh controls, the match-server field updates and `setCanStop` are under server messages; the stop dialog (`openStop`, `onStopYes`) is under controls; event state and its list share a section, with the controls `syncWindowButtons` and `setPaused` and the redraw helper `markLayers`; the call that starts the page sits at the end of the layout controller | A12, A19 |
| K11 | Page: `makeChart` | One very large function builds, draws and handles input for a chart | A12 |
| K12 | `server.py`, `app.py` | The default port 8765 is defined three times: in `MonitorServer`, in `MonitorApp` and in the `--port` option | A14 |
