# Change guide

Where code goes, and how a code change is reviewed for structure: [code structure](code-structure.md).

## Planning checklist
1. Find your row in the [change map](index.md#change-map). Read only those documents, then the code you will edit.
2. Does it pass the [belongs test](objectives.md#how-to-judge-whether-a-change-belongs)?
3. List the [constraints](constraints.md) it touches. If one must loosen, stop and ask the owner.
4. What happens when the value or call fails? It must end as `null` or a clear error.
5. What does it cost on the event loop, per tick and per client?
6. Does demo mode need the same field or behaviour, and does the change still run on Linux?
7. Does an open page or an old limits file still work? Pages reconnect to a restarted server without reloading.
8. Name the tests you will add or change, and what only a browser
   ([with agent-browser](assistant-setup.md#manual-browser-checks)) or real hardware can show.
9. Name the documents to update in the same change.
10. Plan one commit per ticket, as the [work plan](work-plan.md#how-to-pick-work) says (item 7).

## Recipe: add a metric end to end
1. **Source.** `live_resource_monitor/cpu.py`, `gpu.py` or `netmon.py`: add the field to `sample()`, `None` on any
   failure. For GPU also add it to `SAMPLE_KEYS`; for counter-based network values, to `_RATE_KEYS`. Changing
   `info()` changes `hello`.
2. **Demo.** Add it to the matching class in `live_resource_monitor/demo.py` with the same key and type. A ping
   statistic must also go into the demo's `_window_stats`; a "since the previous sample" field into its `_target`
   (`DemoPingTest`).
3. **Tests.** Key sets in `tests/test_cpu_gpu.py` or `tests/test_netmon.py`; the fixed shapes in
   `tests/test_demo.py` (`CPU_SAMPLE`, `GPU_SAMPLE`, `TARGET`, `WIFI`, `NET_SAMPLE`); fakes in
   `tests/test_server.py` (`FakeCpu`, `FakeGpu`, `FakeNet`). Run on Windows: only there is the demo compared with
   the real collectors.
4. **App.** Usually nothing: the sample passes through.
5. **Page.** As needed: `renderTiles`, `SPARK_DEF`, a series in `createCharts`, `tableValues`
   ([maps](dashboard.md#maps-to-update-when-data-or-limits-change)). Handle `null` and a missing field.
6. **Optional:** a limit (next recipe); a lag rule in `live_resource_monitor/diagnosis.py` with tests.
7. **Docs:** [data sources](data-sources.md); [modules](modules.md) if names changed.

## Recipe: add or change a limit
To **change a default** only: edit `_SPEC` in `live_resource_monitor/thresholds.py`, the matching entry in
`tests/fixtures/approved_limits.json` (same number type), tests that assume the old value, and
[limits](limits.md) (table and reason). `DemoScenarioTest` asserts which limits the demo data crosses and some of
their levels, so check it. Users with a saved file keep their old values ([saved file](limits.md#saved-file)).
Changing defaults needs the owner's agreement.

To **add a limit**, in this order:
1. `live_resource_monitor/thresholds.py`: a `_SPEC` row (position sets display and replay order).
2. Same file: return the id from `metric_values`. Without it every tick fails in `_feed_thresholds` and **no**
   limit is judged, while samples keep flowing. `GuardTest` catches this.
3. `live_resource_monitor/app.py`: add the id to `_LIMIT_AREA` ([why](diagnosis.md#limit-findings-added-by-the-app)).
   `GuardTest` catches this too.
4. `tests/fixtures/approved_limits.json`: the same entry at the same position.
5. `tests/test_thresholds.py`: `LagCheckSupportTest` expects the number of ids; add mapping and engine tests.
6. Page: `CHART_METRICS` and `LIM_SHORT` for a chart line, `TAG_METRICS` for a tile tag, `INFO_LIMITS` for the
   popover. The editor row appears by itself from `hello`.
7. Demo: if the made-up values cross the new default, `DemoScenarioTest` expects a different set of events.
   Decide whether the scenario in `live_resource_monitor/demo.py` should show the limit.
8. [limits](limits.md).

Old saved files still load; the new id gets its default. Removing or renaming an id makes old entries "unknown"
(warned and ignored). A **new direction or event rule** also changes `_step`, `_check_order`, `_worse`, the worst
peak choice in `_limit_finding`, and in the page `limitErrors`, `DIR_WORD` and `limitLine`.

## Recipe: add a dashboard block or info text
Info text only: edit `INFO` (and `INFO_LIMITS` or `INFO_ALSO`). Hedge it, keep it true on any PC, and check that
it matches the code. `HelloAndPageTest` expects some phrases of these texts.

New block (panel or tile):
1. Plan the space first: a new row makes the page longer. The sizes are in
   [CSS layout](dashboard.md#css-layout-and-theming).
2. Markup. Panel: a `section` in `#panelsSec` with class `panel` and a new `p-...` class, added to the span rule of each
   width range. Tile: a `div.stat` with an id in `#statsSec`, with a `.nm` name; wire its id in `init`,
   `SPARK_DEF`, `TAG_METRICS` and `renderTiles` as needed.
3. An info button (`class="info"`, `data-info`, `aria-label="About <title>"`, `aria-expanded="false"`,
   `aria-haspopup="dialog"`) and its `INFO` entry.
4. **Register it for layout editing:** add the id to `LAY_TILE_IDS` or `LAY_PANEL_IDS`, and for a panel **also**
   a default place in `LAY_PANEL_PLACE`. `LayoutRegistryTest` fails for a block missing from the id lists, but sees
   only class `stat` with an id and `p-` classes: keep that naming. It does not check `LAY_PANEL_PLACE`; without a
   place there, `layMount` throws and at 1200 px and wider the page never connects. A registered id without an
   element turns layout editing off. A 13th tile starts a new default row.
5. `tests/layout_script_check.js`: add the element to its stub (`TILES` or `PANELS`) and change its block count
   (21). Until the stub has it, the check fails.
6. Saved layouts: a new id leaves old saved values valid (the block takes its default place, which may meet moved
   blocks). **Removing or renaming an id discards every layout the page saved; a higher minimum or lower maximum
   discards those that break it** (`layCheck`). Say so. A change to the saved format needs a new `v`
   ([D25](decisions.md#d25-saved-layouts-are-version-2)).
7. For a time chart: `canvas.chart`, plot box, tooltip, legend and time ids; add it in `createCharts` and to the
   order in the `cursorTimes` hook; add `CHART_METRICS` if it has limits.
8. Keep the [performance lessons](dashboard.md#charts-and-performance-lessons) and the
   [layout code rules](dashboard.md#layout-editing).
9. Verify: syntax check, `tests/test_layout_script.py` **with Node.js** (without it `LayoutScriptTest` is
   skipped), and the [browser checklist](testing.md#browser-checklist), including a load at 1200 px or wider.
   Update [dashboard](dashboard.md).

## Recipe: update the bundled library
1. Ask the owner first. It is new third-party code, and getting it is a download.
2. Take the release from the source `README.md` names. Check its license; keep `LICENSE` with the files.
3. Replace the files in `live_resource_monitor/static/vendor/gridstack/` byte for byte: never edit or reformat
   them. Renaming one also means `_VENDOR_FILES`, the page's two tags, `tests/test_vendor.py` and
   `VendorRoutesTest`. Keep `.gitattributes`.
4. Only then put the new SHA-256 values (base64) into `tests/test_vendor.py`.
5. Read the new code or types for what the page relies on: the `GridStack.init` options in `layMount` (version
   14.1.0 turns `float: true` into mode `float`), `makeWidget`, `update`, `setStatic`, `setAnimation`,
   `destroy(false)`, the four drag and resize events, the `gridstackNode` property, the stylesheet test in
   `layStyled`, and the library class names used in the page's CSS. The grid's `maxRow` and each block's `maxW`
   and `maxH` must still hold while a block is dragged or resized.
6. The CSP allows no `eval` and no other host. The new files must need neither, and no HTML from the page.
7. Update the version in `README.md`, [D20](decisions.md#d20-bundle-the-layout-library-no-cdn),
   [modules](modules.md) and any behaviour in [dashboard](dashboard.md#layout-editing).
8. Run all tests **with Node.js installed**, then every layout row of the
   [browser checklist](testing.md#browser-checklist). `LayoutScriptTest` says nothing about dragging or drawing.

## Recipe: add a protocol message
Client to server:
1. A branch in `_on_message` (`live_resource_monitor/app.py`). Validate every field before changing anything and
   raise `ValueError` with a message fit for the user.
2. **Return from your branch.** A branch that does not return falls through to the `config` broadcast, which is
   meant for `set_interval` and `set_game_server`. A returned dictionary goes to the sender only.
3. Keep it under the client payload limit. In the page, call `send` and handle failure.

Server to client:
1. Build it in the app and use `broadcast` with `_JSON` (no NaN). If a new client needs the state, add it to
   `hello` or to `_connect_extra` (queued after `history`).
2. Handle it in `handleMessage`; build DOM text safely.
3. Mind the per-client queue: frequent extra messages fill it sooner.

Both: tests in `tests/test_server.py` (good input, bad input, broadcast and order), then
[protocol](protocol.md).

## Recipe: add a data source
1. Check C1, C2, C3, C6 and C7 first. No subprocess, no new package, no new outbound traffic.
2. Prefer a collector with `info`, `sample`, `close`. Set `argtypes` and `restype`, load DLLs by full System32
   path, check every return code, and make each failure `None`.
3. Time the call. If it can take more than a few milliseconds or can hang, keep it off the loop, as the GPU read
   or the ping threads do.
4. Wire it into `MonitorApp` with a constructor argument so tests can pass a fake; close it in `stop`.
5. Give it a demo twin in `live_resource_monitor/demo.py`. In `app.py`, import the real module only inside a
   `_real_...` helper, so the core still runs on Linux (`PortableCoreTest`).
6. Test the pure parts with fixed input; keep live tests light; skip Windows-only tests with a `needs Windows:`
   reason. Then follow "add a metric".
7. Update [data sources](data-sources.md) (shape and gotchas), [modules](modules.md), [overview](overview.md).

## Recipe: anything touching network exposure or privacy
This covers listen address, routes, headers, CSP, `Host` or `Origin` checks, size limits, ping targets, new
traffic, what is collected, logged or saved, Docker's published port and the finder tool.
1. Read [constraints](constraints.md) C1 to C7, C10, C12 and C14, and [protocol](protocol.md).
2. Write down: what new data leaves the process, who can reach it, and what is stored where.
3. Ask the owner before any loosening. Do not treat it as an implementation detail.
4. Edit as needed: `live_resource_monitor/server.py` (`HOST`, `LISTEN_ADDRESSES`, `_host_names`, `_origins`,
   `_CSP`, `_VENDOR_FILES`: a new route is a new table row, never a path built from the URL),
   `live_resource_monitor/netmon.py` (targets, Wi-Fi structs), `live_resource_monitor/addresses.py` (game server
   rules), `live_resource_monitor/app.py`, `Dockerfile`.
5. Keep the `--bind` guards in the parser, `MonitorApp` and `MonitorServer` as strict as they are. The tests do
   not cover everything here ([C4](constraints.md#c4-listen-on-127001-only)).
6. Add **negative** tests (what must be refused), as `HttpRoutesTest`, `HandshakeTest` and `BindRuleTest` do.
   Never weaken one.
7. Update constraints, protocol and, if behaviour users rely on changed, `README.md`.

## Recipe: change a requirement
1. Find the row in the [requirement list](requirements.md). Its Source names the home document.
2. Change the row in the same change as the code or document. Add a history entry when change protocol rule 1 requires one.
3. When you build a `decided` row, set it to `built` and replace each `planned:` entry with the test's class name.
4. Name the ids, tests and documents in the spec.
5. Run the harness check.
