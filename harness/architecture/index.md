# Architecture index

## What this project is
live-resource-monitor is a local dashboard for Windows: CPU, GPU and game-network readings, live and for the last
hour, to help find where lag comes from. A Python process (standard library, no admin rights) reads Windows,
pings a few targets and serves a dashboard with a WebSocket stream on `127.0.0.1`. Its blocks can be arranged
with one bundled library. Limits turn readings into events; a lag check names the likely source.

## How to use this folder
1. Find your task in the change map. Read only the documents in that row, then the code you will edit.
2. Check the rules at the bottom of this page.
3. Plan with the checklist in the [change guide](change-guide.md). Place new code by [code structure](code-structure.md).
4. Verify as the row says, and report what you could not verify.

Paths in backticks start at the project root. Short module names such as `app.py` mean files in
`live_resource_monitor/`.

## Document map
| Document | Answers | Read it when |
|---|---|---|
| [objectives](objectives.md) | Purpose, goals and targets, non-goals, does a change belong | Judging a new idea |
| [overview](overview.md) | Components, command line, threads, life of a sample, history, demo, Docker | You are new, or change timing or wiring |
| [modules](modules.md) | What each file owns, its names, platform and tests | Deciding where code goes |
| [developer tools](devtools.md) | The developer checks in `devtools/`: what each owns, its hooks and tests | Changing a developer check |
| [code structure](code-structure.md) | Layers, allowed imports, strategies, one job each, functions or classes, page layers, known deviations | Adding or moving code, or reviewing a code change |
| [data sources](data-sources.md) | Windows APIs, sample shape, units, `null`, gotchas | Touching a value or a collector |
| [protocol](protocol.md) | Routes, WebSocket messages, security checks, size limits | Touching server, messages or the page's connection |
| [limits](limits.md) | Event engine, defaults, saved file, replay | Touching limits or events |
| [diagnosis](diagnosis.md) | Lag-check rules and what they cannot know | Touching findings |
| [dashboard](dashboard.md) | Page structure, hard rules, layout editing, theme, speed, accessibility, hooks | Touching the page |
| [constraints](constraints.md) | Rules that must never break, where enforced, which test | Planning any change |
| [decisions](decisions.md) | Why it is built this way | Questioning a design choice |
| [decisions 2](decisions-2.md) | Decisions D26 onward | Questioning a design choice from D26 on |
| [requirements](requirements.md) | Each requirement id, its status, its source and its test | Changing a requirement or asking what is built |
| [requirement history](requirements-history.md) | The dated record of changed rows | Changing a requirement row |
| [testing](testing.md) | Windows and container tests, demo checks, browser checklist, overhead, unverified parts | Verifying |
| [change guide](change-guide.md) | Checklist and step-by-step recipes | Writing the plan |
| [issue status](issue-status.md) | What each GitHub issue status means, who sets it, and how | Starting, handing over or finishing a ticket |
| [work plan](work-plan.md) | Every ticket in groups, the order to do them in, how to pick work, the group graph | Choosing what to work on next |
| [assistant setup](assistant-setup.md) | Commands an assistant may run, manual browser checks with agent-browser, its cautions and the files that set it up | Setting up an assistant or changing its rules |

## Change map
All "test_..." names are files in `tests/` or `devtools/`. "Browser" means the [checklist](testing.md#browser-checklist).
Browser checks are run with agent-browser ([how](assistant-setup.md#manual-browser-checks)).

| If you change | Read | Edit | Verify with |
|---|---|---|---|
| Where code goes: a new module, class, page section or swappable part | [code structure](code-structure.md), [modules](modules.md) | The module or page section; for a new module also `code-structure.md` and `tests/test_architecture.py` | test_architecture; the [review checklist](code-structure.md#review-checklist) |
| A new or changed value in the sample | [data sources](data-sources.md), [change guide](change-guide.md) | `cpu.py`, `gpu.py` or `netmon.py`; `demo.py`; page; fakes | test_cpu_gpu, test_netmon, test_demo, test_server; browser |
| A limit, default or event rule | [limits](limits.md), [change guide](change-guide.md) | `thresholds.py`, `app.py`, page, `tests/fixtures/approved_limits.json` | test_thresholds, test_server, test_demo; browser |
| A lag-check rule or text | [diagnosis](diagnosis.md) | `diagnosis.py` (limit findings: `app.py`) | test_store_diagnosis, test_server, test_demo |
| A block (panel or tile), chart or info text | [dashboard](dashboard.md), [change guide](change-guide.md) | `live_resource_monitor/static/index.html`; for a new block also `tests/layout_script_check.js` | Script syntax check; test_demo, test_layout_script; browser |
| Moving and resizing blocks, or the saved layout | [layout editing](dashboard.md#layout-editing), [decisions](decisions.md#d21-read-block-positions-from-grid-nodes-not-save) | The page's layout sections, `tests/layout_script_check.js` | test_layout_script (with Node.js); layout rows in the browser |
| The bundled library | [recipe](change-guide.md#recipe-update-the-bundled-library), [constraints](constraints.md) | `live_resource_monitor/static/vendor/gridstack/`, `tests/test_vendor.py`; ask the owner first | test_vendor, test_server, test_layout_script; browser |
| A WebSocket message or HTTP route | [protocol](protocol.md), [change guide](change-guide.md) | `server.py`, `app.py`, page | test_server, test_demo; browser |
| Timing, threads, memory or speed | [overview](overview.md), [testing](testing.md) | `app.py`, `server.py`, `netmon.py`, page | test_server; overhead check |
| A new data source | [data sources](data-sources.md), [change guide](change-guide.md) | A collector, `demo.py`, `app.py`, page, tests | Windows tests and container tests; timing |
| Command line or saved settings | [overview](overview.md), [limits](limits.md) | `app.py`, `thresholds.py` | test_server, test_thresholds, test_demo |
| Network exposure or privacy | [constraints](constraints.md), [protocol](protocol.md), [change guide](change-guide.md) | `server.py`, `netmon.py`, `addresses.py`, `app.py` | test_server, test_netmon, test_demo; ask the owner first |
| The match-server finder | [modules](modules.md), [constraints](constraints.md) | `tools/find_game_server.py` | test_find_game_server; live capture stays unverified |
| Demo mode | [overview](overview.md#demo-mode), [constraints](constraints.md) | `live_resource_monitor/demo.py`, `app.py`, page | test_demo; demo in a browser |
| Docker | [overview](overview.md#docker-shape), [decisions](decisions.md), [testing](testing.md#container-tests) | `Dockerfile`, `.dockerignore`, `README.md`, `.github/workflows/ci.yml` (the `docker` job) | Build, container tests, health check; the `docker` CI job |
| A function in a marked page region (`// ---- <name> BEGIN` to `// ---- <name> END`) | [testing](testing.md#windows-tests) | `live_resource_monitor/static/index.html`: the region, keeping both marker lines | test_page_logic (with Node.js); browser |
| Chart, state or helper code in a marked page region (state data, number helpers, small helpers, chart and state, sample lookup, format interval) | [dashboard](dashboard.md), [testing](testing.md#windows-tests) | `live_resource_monitor/static/index.html`: the region, keeping both marker lines | `node --test tests/page_logic.test.js` (with Node.js); [browser checklist](testing.md#browser-checklist) |
| The publishing checks: the repo guard for personal and local-only text | [developer tools](devtools.md), [constraints](constraints.md) (C14) | `devtools/repo_guard.py`; its hook entries in `.pre-commit-config.yaml` | `devtools/test_repo_guard.py`; a hook run |
| A harness document: its lines, links, paths or ids | [keeping these documents true](#keeping-these-documents-true) | `devtools/harness_check.py` | `test_harness_check`; `python devtools/harness_check.py` |
| A decision record | [decisions](decisions.md) | `decisions.md`, `decisions-2.md` | the harness check ([testing](testing.md#document-checks)) |
| A requirement row or its history | [recipe](change-guide.md#recipe-change-a-requirement) | `requirements.md`, `requirements-history.md` | the harness check (`testing.md`) |
| Choosing or starting a ticket | [work plan](work-plan.md), [issue status](issue-status.md) | The issue's GitHub status | The status reads back as set |

## Rules that must never break
Full text, reasons and tests: [constraints](constraints.md).

- C1: the monitor uses the standard library only (developer tools, CI and tests may use pinned libraries); nothing
  from the internet; one bundled library, never edited.
- C2, C3: no admin rights in the monitor; never touch the game process.
- C4, C5: loopback only (one demo exception); keep the `Host`, `Origin` and input checks.
- C6, C7: only the listed pings leave the PC; no Wi-Fi names or hardware addresses.
- C8, C13: unknown is `null`; never present a guess as a cause.
- C9: demo mode changes neither real mode nor saved limits.
- C10 to C12: server data is shown as text only (the library gets no HTML); nothing slow on the event loop;
  bounded in-memory history.
- C14: nothing personal or specific to one PC in the repository.

## Keeping these documents true
- Update the affected document **in the same change** as the code. A stale sentence causes the next wrong change.
- Each fact has one home (see the document map). Elsewhere, link to it.
- Use real names. Take numbers from the code, not memory:
  `python -m live_resource_monitor --help` and
  `python -c "from live_resource_monitor.thresholds import default_config; print(default_config())"`.
- Where a document and the code disagree, the code shows what happens. Say so, then fix the document, or the code
  if it breaks a rule.
- Line limits: this page 110; `limits.md`, `protocol.md`, `modules.md`, `data-sources.md`, `testing.md`, `devtools.md` 220; others 160.
