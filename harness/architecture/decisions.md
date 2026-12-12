# Decisions

Decisions D26 onward are in decisions-2.md

Short records: what was decided, why, and what would justify looking again. Hard rules:
[constraints](constraints.md).

## D1. Standard library only
Why: one plain Python install runs it; no packages to trust or update; the page works offline. The page's one
bundled library is the exception ([D20](#d20-bundle-the-layout-library-no-cdn)).
Revisit if: a needed feature cannot reasonably be built with the standard library and `ctypes`.

## D2. No admin rights in the monitor
Why: trust and safety. The cost is accepted: no CPU temperature and no automatic match-server detection.
Revisit if: the owner wants an optional elevated helper. It would stay separate and opt-in.

## D3. Never touch the game process
Why: safety and anti-cheat risk. This also rules out FPS and frame-time capture.
Revisit if: not planned.

## D4. A small own HTTP and WebSocket server
Why: the standard library has no WebSocket server. Fixed routes and strict parsing keep the attack surface small.
Revisit if: many routes, uploads or authentication are ever needed.

## D5. Loopback only, with Host and Origin checks
Why: there is no login. Loopback keeps other machines out; the checks keep out DNS rebinding and other websites.
Revisit if: remote access becomes a goal. That needs authentication first.

## D6. One asyncio loop, threads only where a call can stall
Why: simple ordering. A GPU driver read was measured to stall for hundreds of milliseconds now and then, so it
has one worker with never two reads at once. Pings block for up to a second, so each target has a thread.
Revisit if: CPU, counter or Wi-Fi calls start taking tens of milliseconds; then move them off the loop too.

## D7. One hour of history, in memory, in both server and page
Why: enough to look back at a session, bounded memory, nothing written to disk.
Revisit if: looking back after a restart matters enough to accept disk writes and a privacy review.

## D8. Keep history as JSON text and send it in chunks
Why: building a full copy for each connecting client broke the memory budget.
Revisit if: clients need filtered or different history.

## D9. CPU clock from PDH counters
Why: nominal frequency times processor performance tracked the real clock; the registry value did not on a hybrid
CPU. Revisit if: a better source exists that needs no admin rights.

## D10. Two public ping anchors; "internet" is the better of them
Why: one irregular server should not blame the connection. Limits take the lower value, the lag check the milder
health. Revisit if: an anchor stops answering ping, or users need their own anchors (see rule C6).

## D11. Limits make episodes, not alarms
Why: two levels, hold time, a clear margin and a merge window turn one problem into one event.
Revisit if: events still flood or hide short real problems.

## D12. A limit change replays the stored hour
Why: lines, pins and the event list then always agree with the current settings. Cost: event ids restart.
Revisit if: users need to keep what the old limits reported.

## D13. Defaults are constants in code, pinned by a fixture
Why: they were chosen deliberately; `tests/fixtures/approved_limits.json` makes a silent change fail a test.
Revisit if: defaults must differ per machine.

## D14. The lag check is separate from the editable limits
Why: its rules combine several readings with fixed thresholds and hedged wording; limits judge one value each.
Limit results are added to its list. Revisit if: users expect their edits to change its rules too.

## D15. GPU thermal flags count only while the GPU is busy
Why: some laptop GPUs report a thermal flag while idle, which gave a false warning.
Revisit if: a reliable way appears to tell a real limit from that idle flag.

## D16. The page's own code is one hand-written file with canvas charts
Why: no build step, a very strict CSP; canvas with max bucketing handles an hour of samples.
Revisit if: the file becomes too hard to change. Splitting it needs new fixed routes.

## D17. Docker is for the demo and tests only
Why: a Linux container cannot read a Windows PC's CPU, RAM, GPU, Wi-Fi or router. Real values from inside it
would describe the wrong system, so real monitoring stays a normal Windows command.
Revisit if: a supported way appears to measure the Windows host from a container without breaking rules C2, C4
and C6.

## D18. Demo mode runs the real pipeline on made-up collectors
Why: anyone can see and check the server, limits, lag check and page without Windows hardware or network
traffic. It may bind `0.0.0.0` so a container can publish the port, and it leaves saved limits alone. The cost
is that collectors are imported lazily and `demo.py` repeats some network logic.
Revisit if: demo behaviour starts to need special cases in the engine, lag check or page. Today the page's only
one is the badge and title.

## D19. Finding the match server is a separate, optional tool
Why: it needs an administrator terminal and packet capture, which the monitor refuses. Some anti-cheat systems
dislike capture tools, so running it is the user's choice. It uses only header fields, keeps no payload and
sends no packets.
Revisit if: an unelevated way to learn the server address appears. Live capture still needs a first real test.

## D20. Bundle the layout library, no CDN
Moving and resizing blocks uses GridStack 14.1.0 (MIT, no dependencies), kept unchanged in
`live_resource_monitor/static/vendor/gridstack/`.
Why: a maintained library does drag and resize. Bundling keeps the page offline-capable with nothing from the
internet, lets the CSP stay at `'self'`, and pins the exact bytes by hash. A CDN would need another host in the
CSP, would break rule C1 and could change under the page.
Revisit if: the library needs a fix ([update recipe](change-guide.md#recipe-update-the-bundled-library)), is no
longer kept up, or a small own solution would do.

## D21. Read block positions from grid nodes, not save()
The lesson behind the reading and storing rules of [layout editing](dashboard.md#layout-editing). The first version
read the layout with GridStack's `save()`, which leaves out `w` or `h` when it equals 1 or the block's minimum: 14
of the 21 default blocks. So saved layouts were rejected after a reload, keyboard resize did nothing at minimum
size, and a move was lost after the window went below 1200 px and back. Only a browser check noticed.
Why now: every grid node holds all four values; what is stored must pass the same check that loads it; and
`tests/layout_script_check.js` runs the page's layout code with the real library, so a stand-in cannot hide this.
Revisit if: a library update changes `gridstackNode` or `save()`.

## D22. Free placement
`float: true`: blocks stay where the user puts them, and an overlap pushes the other block aside.
Why: the library should not rearrange blocks on its own. The cost: a pushed block does not slide back, and gaps
can remain until the user moves it or presses Reset.
Revisit if: users find the gaps or the one-way pushing a nuisance.

## D23. One set of layout limits for the grid, keys and check
The grid, the arrow keys and `layCheck` take their size and row limits from the same constants, and a layout that
cannot be stored shows a notice.
Why: at first only the keys and `layCheck` had maximums. The grid let a block pass them, `layCheck` then rejected
the whole layout, and nothing more was saved, without any sign. The maximums are generous: room for a chart that
fills a 1440 px window, and for every block stacked in one column. With the real library, `grid.update` with a
height far over the limit also moved the block to the top row and pushed tiles down, so it gets only `layStep`
results. By its code, the library's mouse resize caps the size before that.
Revisit if: real layouts need more room, or a library update changes how `maxRow`, `maxW` or `maxH` act.

## D24. Vertical scrolling is allowed; large screens get bigger charts
Why: the owner saw the page on a large monitor. The fixed-height layout left about a third of that screen empty,
and the text was hard to read. This replaces the old goal that the default fits 1536x760 and 1920x950 without
scrolling ([G7](objectives.md#goals)).
Cost: on smaller screens the lower charts need scrolling.
Revisit if: the owner wants the whole default page on one screen again.

## D25. Saved layouts are version 2
Why: the panel heights, the tile breakpoint and the row limit changed. A layout saved before would put blocks in
the wrong places, and a version number lets the page ignore it without guessing.
Cost: a layout saved before this change is ignored, so the default shows until the user changes a block. The old
value stays stored until then.
Revisit if: a later size change would discard many saved layouts. Then a new version is the honest choice.
