# Dashboard

`live_resource_monitor/static/index.html` holds the page's own markup, CSS and script (one function). It also loads
two bundled GridStack files from the same server, used only for layout editing. No framework and no build step.
The server reads these files again for every request.

## Structure
| Region | Hooks | Content |
|---|---|---|
| Sticky toolbar | `#toolbar` | Title, demo badge, status, match server, window (default 5 min), refresh, pause, limit lines, limits, sound, `#layoutEdit`, `#layoutReset` |
| 12 stat tiles | In `#statsSec`: `tRouter`, `tCf`, `tGoog`, `tGame`, `tBw`, `tWifi`, `tPkt`, `tGpu`, `tGtemp`, `tVram`, `tCpu`, `tRam` | Value, sub line, sparkline, limit tag |
| 9 panels | In `#panelsSec`: classes `p-lat` to `p-thr` | Latency, events, lag check, bandwidth, GPU load and VRAM, CPU and RAM, GPU temperature, GPU power, CPU threads |
| Below | `#tblBox` with `#tblDetails`; `#footer` | Newest 30 samples (built only while open); device names and history span |
| Overlays | `#limitsDlg`, `#infoPop` | Limits editor; the one info popover |

Script sections, in order (search the comment headers): state; data and TTL; bucketing, axes, line runs, sample
lookup; **limits pure** (no DOM, between `BEGIN` and `END`); crosshair; chart object (`makeChart`); stat tiles;
throttle chips and thread bars; lag check; events; chart and stat definitions; render loop; limits editor; sound;
info data and popovers; connection; server messages (`handleMessage`, `setDemo`, `helloThresholds`); controls
(`init`); test hooks; **layout pure** (between `BEGIN layout pure` and `END layout pure`); layout controller.

Data flow: `handleMessage` updates state (`setHistory`, `ingest`, `applyEvents`, `applyThresholds`) and sets
`S.dirty`. `frame` calls `renderAll` only when dirty, not paused and visible. Pause freezes drawing, not intake;
the event list and tags still update.

## Hard rules
1. Nothing from another host. The only extra files are the two the monitor serves ([constraints](constraints.md) C1).
2. Server data goes into the DOM as text only, and the layout library gets no HTML (C10).
3. `null` is never drawn as 0: text shows `-`, lines can break and no thread bar appears. One deliberate
   exception to `-`: a ping tile keeps its last successful value, and shows `lost` when all new pings were lost.
4. One ingest path. `ingest` trims to `ttl_s` by sample time. A sample up to 5 s older than the newest is ignored;
   older than that means the clock moved back, so held samples from that time on are dropped.
5. Limit values come from the server. Do not copy them into the page. "Your limits" comes from the current config.
6. Never colour alone: status, findings, tags, pins and alert chips also use words, icons or shapes.
7. `localStorage` holds only per-viewer choices (`live-resource-monitor.limitLines`,
   `live-resource-monitor.sound`, `live-resource-monitor.layout`), always inside `try`.
8. Texts are hedged (C13) and true on any PC (C14): no hardware sizes, no advice for only one kind of computer.
9. Never assume a processor count. `threadCount` takes the length of the sample's `cores`, else
   `hello.cpu.logical`, else draws no bars.

One rule lives in two places: thermal and power throttle chips are alerts only at `util_pct` >= 30
(`BUSY_PCT` in the page, `BUSY_UTIL_PCT` in `live_resource_monitor/diagnosis.py`).

## Maps to update when data or limits change
| Constant | Decides |
|---|---|
| `CHART_METRICS`, `LIM_SHORT`, `LINE_NEEDS_SERIES` | Which limits are lines and pins on which chart (jitter, loss, Wi-Fi and DPC are on none) |
| `TAG_METRICS` | Which tile shows a tag for an open event |
| `INFO`, `INFO_LIMITS`, `INFO_ALSO` | Popover texts (`title`, `what`, `game_effect`, `tip`), their limits and extra entries |
| `SPARK_DEF`, `createCharts`, `renderTiles`, `tableValues` | Sparklines, chart series, tile texts, table columns |
| `THROTTLE_NAMES`, `ALERT_THROTTLE` | Chip labels and which are alerts |
| `LAY_TILE_IDS`, `LAY_PANEL_IDS`, `LAY_PANEL_PLACE` | Which blocks can be arranged, and where panels sit by default |

## Layout editing
- **Grid.** From 1200 px wide the 21 blocks move (not re-created) into one 12-column GridStack grid with 8 px
  rows. Below that the grid is removed, blocks return to their CSS places, both buttons hide, the saved layout is
  neither used nor changed and edit mode ends.
- **Edit mode.** Locked on every load. `#layoutEdit` unlocks; `#layoutReset` shows only while editing. Drag a
  panel by its title row or a tile anywhere; inputs, buttons (event rows too), selects and canvases never start a
  drag. Resize from the sides and bottom. Starting either closes the info popover.
- **Keyboard.** Blocks get a tab stop only while editing, and `#layoutHelp` joins each accessible name. With the
  block itself focused, arrows move it one column or row and Shift+arrows resize it.
- **Limits**, shared by the grid, keyboard steps and `layCheck`: at most 12 columns wide, 200 rows high
  (`LAY_MAX_ROWS`), ending by row 500 (`LAY_GRID_ROWS`, the grid's `maxRow`: 4000 px). At least: a tile 1 column
  from 1400 px (2 below; `layCheck` allows 1 anywhere) and 11 rows; a panel 3 columns and 20 rows.
- **Default** (`layDefaults`) follows the CSS layout: 12 tiles per row from 1400 px, 6 below; panels as in
  `LAY_PANEL_PLACE`, 192 px high, or 240 px in windows at least 950 px high. The grid is rebuilt when the window
  crosses 1200 or 1400 px wide or 950 px high.
- **Free placement** (`float: true`, which GridStack turns into mode `float`): blocks stay where dropped. A pushed
  block **does not slide back by itself**, so gaps can remain. Reset restores the default.
- **Saved** per browser under `live-resource-monitor.layout`, in grid units. `id` is a tile's element id or a
  panel's `p-` class: `{"v":1,"items":[{"id":"p-lat","x":0,"y":11,"w":6,"h":25}]}`
- It is written only after a user change (drag, resize, arrow key) that alters the layout on screen, never by
  loading or window resizing. Reset removes it; edit mode is not saved. A block missing from the value gets its
  default place. At 1200-1399 px a one-column tile shows two wide, and the next change there saves it so.
- `layCheck` wants exactly these keys, `v` 1, no more items than there are blocks, known unique ids, integers,
  `x >= 0`, `y >= 0` and those limits. **Any fault discards the whole value**; loading then shows no notice.
- **Notice.** `layNote` shows "Layout not saved" when it can't read the blocks, `layCheck` rejects them or the
  browser refuses the write; the stored value stays. It clears when `layNote` stores a layout or finds it equal
  to `LAY.last`, and on Reset. A grid rebuild shows the stored (or default) layout but keeps the notice.
  `#layoutNote` (`role="status"`) hangs under the buttons, taking no toolbar space, and is blank without the grid.

Rules for this code ([why](decisions.md#d21-read-block-positions-from-grid-nodes-not-save)):
- Read positions from grid nodes (`gridstackNode`), **never from GridStack's `save()`** (it can omit `w` and `h`).
- **Never store a layout that `layCheck` rejects** (`layNote` checks before writing).
- **The grid, `layStep` and `layCheck` read the same limit constants; keep it so.** Give `grid.update` only what
  `layStep` returned ([why](decisions.md#d23-one-set-of-layout-limits-for-the-grid-keys-and-check)).
- **Never pass the library HTML**: no `content`, no `renderCB`, no `save()` (which copies a block's HTML).
- If the script, its stylesheet or one of the 21 blocks is missing, the CSS layout stays and both buttons stay
  hidden (`layInit`).
- **Register a new block** in `LAY_TILE_IDS` or `LAY_PANEL_IDS`, a panel in `LAY_PANEL_PLACE` too
  ([recipe](change-guide.md#recipe-add-a-dashboard-block-or-info-text)). `LayoutRegistryTest` (no node) compares
  the two id lists with the markup, where it sees only class `stat` with an id (tile) and `p-` classes (panel);
  any other element added to `#statsSec` or `#panelsSec` still vanishes from 1200 px up. It **does not check
  `LAY_PANEL_PLACE`**: a panel missing there makes `layMount` throw, and a page loaded that wide never connects.
- After a layout change `layFlush` refreshes cached chart positions in the next frame. While paused it redraws
  charts from frozen data; sparklines keep their old bitmap until resume.
- `tests/layout_script_check.js` depends on the form of this code ([testing](testing.md#the-layout-script-check)).

## CSS layout and theming
- CSS stat columns: 12, then 6 below 1400 px, 4 below 1000, 2 below 700 (there also 16 px side padding).
- Panels use 12 columns. From 1200 px: latency 6, events 3, lag check 3, the other six 4 each (three rows). From
  700 to 1199: latency 12, the rest 6. Below 700: all 12.
- Panel rows are 190 px, or 240 px in windows at least 950 px high. Three panel rows are why the default fits
  without scrolling at the target sizes. **A tenth panel adds a row and breaks that fit.**
- The limits table stacks into blocks below 480 px.
- Colours are CSS variables on `:root`. Dark values are written **twice**: under `prefers-color-scheme: dark`
  (unless `data-theme="light"`) and under `:root[data-theme="dark"]`. Change both.
- Canvas colours are cached (`readTheme`, `THEME_VARS`) and reread only after the system colour scheme changes.
  Nothing sets `data-theme` today; a theme switch would also have to set `THEME.stale` and `S.dirty`.

## Charts and performance lessons
Targets are G8 in [objectives](objectives.md#goals).

- `bucketCore` keeps the **maximum** per bucket (about 1.5 px each), so spikes survive downsampling. Bucket edges
  are multiples of the bucket length, so lines do not shimmer.
- A line breaks on a gap over 2.5 x the typical spacing, or on an explicit `null` in an otherwise empty bucket.
- Time charts share one cursor. `valueAtTime` also reads raw samples; the bucket alone left blank readouts.
- Grid, lines, limit lines, pins and bars go into a layer canvas once per render; a pointer move copies it.
- **No layout reads on pointer moves, and none after writes in a render.** `measure()` reads first; the canvas
  position is cached. Layout forced by a long event list had made pointer moves slow.
- Derive event data once per change (`rebuildDerived`). Rows update in place; 60 show at first, up to 200.
- Cache label widths and theme colours, batch canvas paths, and write DOM text only when it changed.
- A limit line raises an auto scale only up to twice the data maximum, else the panel says "off scale". Percent
  charts stay 0 to 100.

## Limits UI and sound
- The editor rebuilds rows from the server on each open, sends only changed fields and needs a second click to
  reset. After Save or Reset it closes only on a confirming `thresholds` message. Cancel, Close and Escape discard
  edits. Unsaved edits survive a change made elsewhere.
- Sound is off by default. Audio starts only after the user changes the control. At most one beep per 5 s.
- A beep is wanted only for an open event of the chosen level whose id is not in `LIM.known`, in a non-reset
  message. Event ids restart in each new engine, so `applyEvents` empties `LIM.known` on `reset: true` and then
  knows exactly the ids in that list. Keep both halves. No test in `tests/` covers this.

## Accessibility
- 22 info buttons (each tile, each panel, the throttle chips): 24 px hit area, `aria-label`, `aria-expanded`,
  `aria-haspopup`. A new one needs `class="info"` and a `data-info` key in `INFO`.
- The popover has `role="dialog"` and takes focus. Escape, Close or a second click returns focus; an outside click
  does not. Escape closes the popover first, then clears the crosshair and event selection.
- Time charts are focusable (arrow keys move the cursor); thread bars are focusable and labelled; event rows are
  buttons; the limits editor is a native `<dialog>`.
- Stacking from bottom to top: chart tooltip, info button, toolbar, popover.

## Test hooks (`window.liveResourceMonitor`)
Browser checks use these names; keep them.

| Hook | Gives |
|---|---|
| `bucketMax`, `ingest`, `renderNow` | Pure bucketing; feed a sample; draw now and return milliseconds |
| `count`, `span`, `latest`, `status` | Held samples, their span in ms, newest sample, connection state |
| `events`, `limits`, `pins`, `lines`, `beeps` | Event copies, current config, pins and lines as drawn, beeps played |
| `info(id)`, `cursorTimes()` | One info entry; the cursor time on each time chart |
| `layout()` | `{available, active, editing, items}`: library usable, grid in use, edit mode, blocks (empty without grid) |

## Demo badge
- `#demoBadge` (`DEMO DATA: not your PC`, fixed in the markup, by the title): hidden at start, no close control.
- `handleMessage` calls `setDemo(msg.demo === true)` on **every** `hello`, which shows or hides it and sets
  ` (demo)` on `document.title`, also after reconnecting to the other kind of server.
- `HelloAndPageTest` checks the badge text and title code as text; layout is a browser check.
