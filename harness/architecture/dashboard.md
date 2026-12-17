# Dashboard

`live_resource_monitor/static/index.html` holds the page's own markup, CSS and script (one function). It also loads two bundled GridStack files from the same server, used only for layout editing. No framework and no build step.
The server reads these files again for every request.

## Structure
| Region | Hooks | Content |
|---|---|---|
| Toolbar | `#toolbar`, `#stopBtn`, `#stoppedLive`, `#stoppedNote` | Title, demo badge, status, match server, window (default 5 min), refresh, pause, limit lines, limits, sound, `#layoutEdit`, `#layoutReset`, Stop monitor (`#stopBtn`: shown only with `hello.can_stop`, disabled while not connected). Pinned to the top only from 1200 px wide; below that it scrolls away with the page. From 1200 px its controls share the title's row where they fit, aligned right. `#stoppedNote` sits under the toolbar, inside `#stoppedLive` (`role="status"`: always in the page, its paragraph hidden while not Stopped), and shows while the status is `Stopped`; its link `#startLink` to `live-resource-monitor:start` sits in `#startPart`, shown only when `hello.can_stop` was true ([rules](protocol.md#what-the-page-does-as-a-client)). The status dot is hollow then (`st-stopped`) |
| 12 stat tiles | In `#statsSec`: `tRouter`, `tCf`, `tGoog`, `tGame`, `tBw`, `tWifi`, `tPkt`, `tGpu`, `tGtemp`, `tVram`, `tCpu`, `tRam` | Value, sub line, sparkline, limit tag |
| 9 panels | In `#panelsSec`, in this order: `p-lat`, `p-lag`, `p-ev`, `p-bw`, `p-gpu`, `p-cpu`, `p-thr`, `p-gtemp`, `p-gpow` | Latency, lag check, events, bandwidth, GPU load and VRAM, CPU and RAM, CPU threads, GPU temperature, GPU power |
| Below | `#tblBox` with `#tblDetails`; `#footer` | Newest 30 samples (built only while open); device names and history span |
| Overlays | `#limitsDlg`, `#stopDlg`, `#infoPop` | Limits editor; the stop confirmation (Cancel focused first; a failed stop with the socket closed closes it with no error, `stopFailureAction`); the one info popover |

Script sections, in order (search the comment headers): state, with the **state data**, **number helpers** and **small helpers** regions; data and TTL, bucketing, axes, line runs, with the **chart and state** region; sample lookup, with the **sample lookup** region; **limits pure** (no DOM, between `BEGIN` and `END`); crosshair; chart object (`makeChart`); stat tiles;
throttle chips and thread bars; lag check; events; chart and stat definitions; render loop; limits editor; sound; info data and popovers; connection; server messages (`handleMessage`, `setDemo`, `helloThresholds`), with the **format interval** region; controls
(`init`); test hooks; **layout pure** (between `BEGIN layout pure` and `END layout pure`); layout controller. Their layers: [code structure](code-structure.md#page-layers).
The six regions above sit between `// ---- <name> BEGIN` and `// ---- <name> END` lines and use no DOM; `tests/page_logic.test.js` runs them in node, alongside the limits region and the throttle chips region.

Data flow: `handleMessage` updates state (`setHistory`, `ingest`, `applyEvents`, `applyThresholds`) and sets `S.dirty`. `frame` calls `renderAll` only when dirty, not paused and visible. Pause freezes drawing, not intake;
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
- **Grid.** From 1200 px wide the 21 blocks move (not re-created) into one 12-column GridStack grid with 8 px rows.
  Below that the grid is removed, blocks return to their CSS places, both buttons hide, the saved layout is neither
  used nor changed and edit mode ends. Tiles are 15 rows (112 px) by default.
- **Edit mode.** Locked on every load; `#layoutEdit` unlocks, `#layoutReset` shows then. Drag a panel by its title or a tile anywhere, except controls and canvases.
  Resize from the sides and bottom. Starting a drag **or** a resize closes the info popover.
- **Keyboard.** Blocks get a tab stop only while editing, and `#layoutHelp` joins each accessible name. With the block itself focused, arrows move it one column or row and Shift+arrows resize it.
- **Limits**, shared by the grid, keyboard steps and `layCheck`: at most 12 columns wide, 200 rows high
  (`LAY_MAX_ROWS`), ending by row 800 (`LAY_GRID_ROWS`, the grid's `maxRow`: 6400 px). At least: a tile 1 column
  from 1800 px (2 below; `layCheck` allows 1 anywhere) and 15 rows; a panel 3 columns and 24 rows.
- **Default** (`layDefaults`) follows the CSS layout: 12 tiles per row from 1800 px, 6 below; panels as in
  `LAY_PANEL_PLACE`, at the heights of `LAY_SIDE_ROWS` and `LAY_CHART_ROWS` (the `_TALL` rows in windows at least
  950 px high). The grid is rebuilt when the window crosses 1200 or 1800 px wide or 950 px high.
- **Free placement** (`float: true`, which GridStack turns into mode `float`): blocks stay where dropped. A pushed block **does not slide back by itself**, so gaps can remain. Reset restores the default.
- **Saved** per browser under `live-resource-monitor.layout`, in grid units. `id` is a tile's element id or a
  panel's `p-` class: `{"v":2,"items":[{"id":"p-lat","x":0,"y":15,"w":8,"h":58}]}`.
- It is written only after a user change (drag, resize, arrow key) that alters the layout on screen, never by
  loading or window resizing. Reset removes it; edit mode is not saved. A block missing from the value gets its
  default place.
- Below 1800 px, if a saved tile is one column wide, every tile takes its default place and the saved panels move down together, keeping their places relative to each other, as far as needed for the highest one to start at row 30 (the rows the default tiles use).
  If that would push any panel past the grid's last row (row 800), the default layout (`layDefaults`) shows instead. Showing either stores nothing.
  Until a user change is made in that window, 1800 px or wider shows the wide layout again; after such a change, the narrower arrangement is what is saved and shown at every width.
- `layCheck` wants exactly these keys, `v` 2, no more items than there are blocks, known unique ids, integers,
  `x >= 0`, `y >= 0` and those limits. **Any fault discards the whole value**; loading then shows no notice. A `v` 1
  value (old sizes) is ignored without notice and stays stored until the next change ([D25](decisions.md#d25-saved-layouts-are-version-2)).
- **Notice.** `layNote` shows "Layout not saved" when it can't read the blocks, `layCheck` rejects them or the
  browser refuses the write; the stored value stays. It clears when `layNote` stores a layout or finds it equal to `LAY.last`, and on Reset. A grid rebuild shows the stored (or default) layout but keeps the notice.
  `#layoutNote` (`role="status"`) hangs under the buttons, taking no toolbar space, and is blank without the grid.

Rules for this code ([why](decisions.md#d21-read-block-positions-from-grid-nodes-not-save)):
- Read positions from grid nodes (`gridstackNode`), **never from GridStack's `save()`** (it can omit `w` and `h`).
- **Never store a layout that `layCheck` rejects** (`layNote` checks before writing).
- **The grid, `layStep` and `layCheck` read the same limit constants; keep it so.** Give `grid.update` only what
  `layStep` returned ([why](decisions.md#d23-one-set-of-layout-limits-for-the-grid-keys-and-check)).
- **Never pass the library HTML**: no `content`, no `renderCB`, no `save()` (which copies a block's HTML).
- If the script, its stylesheet or one of the 21 blocks is missing, the CSS layout stays and both buttons stay
  hidden (`layInit`).
- **Register a new block** in `LAY_TILE_IDS` or `LAY_PANEL_IDS` (a panel also in `LAY_PANEL_PLACE`)
  ([recipe](change-guide.md#recipe-add-a-dashboard-block-or-info-text)). `LayoutRegistryTest` (no node) compares the
  id lists with the markup, seeing only class `stat` with an id and `p-` classes; any other element in `#statsSec`
  or `#panelsSec` still vanishes from 1200 px up. It **does not check `LAY_PANEL_PLACE`**: a panel missing there
  makes `layMount` throw, and a page loaded that wide never connects.
- After a layout change `layFlush` refreshes cached chart positions in the next frame. While paused it redraws
  charts from frozen data; sparklines keep their old bitmap until resume.
- `tests/layout_script_check.js` depends on the form of this code ([testing](testing.md#the-layout-script-check)).

## CSS layout and theming
- Stat columns: 12; 6 below 1800 px, 4 below 1000, 2 below 700 (16 px side padding). Tile values scale with the tile width (container query units).
- Panels: 12 columns. From 1200 px: latency 8 wide and two rows high (as tall as lag check and events stacked), lag
  check and events 4 each, the other six 6 each. 700-1199: latency 12, the rest 6. Below 700: all 12.
- Panel heights: `--h-side` (lag check, events) and `--h-chart` (charts), set on `.panels`: 224 and 336 px;
  272 and 400 px at 950 px high or more; 240 and 300 px below 700 px. No fixed row count: the page scrolls.
- Text sizes are set per rule in the page's CSS; chart sizes by `ML`, `MR`, `MT`, `MB`, `LINE_LABEL_H` and the canvas fonts.
- The limits table stacks into blocks at 820 px wide or less.
- Chart legends wrap in narrow panels, judged by the **panel's** width (`.panel` is `container-type: inline-size`): at 520 px or less, and latency at 720 px or less, the legend is 40 px high; latency at 420 px or less, 60 px; latency at 340 px or less, 80 px (4 lines).
  For a given width the height is fixed, so hovering never resizes a plot.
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
- A limit line lifts an auto scale to at most twice the data maximum, else "off scale". Percent charts: 0 to 100.

## Limits UI and sound
- The editor rebuilds rows from the server on each open, sends only changed fields and needs a second click to reset. After Save or Reset it closes only on a confirming `thresholds` message. Cancel, Close and Escape discard edits. Unsaved edits survive a change made elsewhere.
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
  buttons; the limits editor and the stop confirmation are native `<dialog>`s, and the stop one focuses Cancel first.
- The stopped notice is announced when it appears. The stopped text is always in the DOM, inside a hidden `<p>` (`#stoppedNote`) within the always-present `role="status"` container `#stoppedLive`; un-hiding that `<p>` is what triggers the announcement. Whether a screen reader says it: not tested here.
- Stacking from bottom to top: chart tooltip, info button, toolbar, popover. The hovered or focused panel rises above its neighbours, so its tooltip is not covered.

## Test hooks (`window.liveResourceMonitor`)
Browser checks use these names; keep them.

| Hook | Gives |
|---|---|
| `bucketMax`, `ingest`, `renderNow` | Pure bucketing; feed a sample; draw now and return milliseconds |
| `count`, `span`, `latest`, `status` | Held samples, their span in ms, newest sample, connection state: `Live`, `Stalled`, `Reconnecting` or `Stopped` |
| `events`, `limits`, `pins`, `lines`, `beeps` | Event copies, current config, pins and lines as drawn, beeps played |
| `info(id)`, `cursorTimes()` | One info entry; the cursor time on each time chart |
| `layout()` | `{available, active, editing, items}`: library usable, grid in use, edit mode, blocks (empty without grid) |

## Demo badge
- `#demoBadge` (`DEMO DATA: not your PC`, fixed in the markup, by the title): hidden at start, no close control.
- `handleMessage` calls `setDemo` on every `hello`: shows or hides the badge and sets ` (demo)` in the title.
- `HelloAndPageTest` checks the badge text and title code as text; layout is a browser check.
