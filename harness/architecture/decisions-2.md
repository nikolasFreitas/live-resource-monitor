# Decisions, D26 onward

Short records, as in [decisions](decisions.md). Hard rules: [constraints](constraints.md).

## D26. Standard library for the monitor, libraries elsewhere
The monitor's collectors and its local server use the standard library only. Other code (page, MCP server, developer tools, CI, tests, analysis) may use libraries that are widely used, actively maintained and licensed to permit bundling.
Why: the monitor needs no install step; the other code has its own pinned choice.
Status: decided, not built

## D27. The CPU temperature reading is in scope
The CPU temperature reading is in scope (RQ-DATA-01), within the existing constraints.
Why: it is kept only where it stays within them.
Status: decided, not built

## D28. A bundled pixel font counts as a page library
A bundled open-licence pixel font counts as a page library (RQ-DASH-06).
Why: a font is a data file with a pinned hash, and the rule permits only the monitor's own files.
Status: decided, not built

## D29. The page follows the new page layout
The page follows the new page layout (RQ-DASH-03 to RQ-DASH-05).
Why: one design was approved, and the rank is the only per-viewer order.
Status: decided, not built

## D30. The grid library is retired
The grid library is retired; the page layout is fixed; saved layouts are removed. D20 to D23 and D25 are superseded.
Why: no panel needs to move, and a fixed layout is simpler to keep correct.
Status: decided, not built

## D31. No CPU heat-throttling finding
No CPU heat-throttling finding (RQ-LAG-01); a CPU temperature limit ships enabled with low confidence (RQ-LIM-03).
Why: nothing attributes the thermal zone to the processor, so a finding would be a guess.
Status: decided, not built

## D32. The MCP server is a separate read-only stdio program
The MCP server is a separate local program: stdio only, in its own folder, read-only by construction, private by default, with no token. It is accepted as a second local reader.
Why: it opens no listening port, so C4 and C5 hold, and the private default limits exposure.
Status: decided, not built

## D33. A requirement change is specified before it merges
A change to a requirement is specified before it merges: the spec names the ids it touches, the tests it names and the documents it changes. A reviewer checks the spec's content.
Why: CI cannot read issue bodies, and the checks that can run run on repository files.
Status: decided, not built

## D34. Names and addresses are checked locally, not by CI
Names, addresses and the account name are checked by a local check outside the repository, not by CI.
Why: a published check would need the names inside the repository.
Status: built
