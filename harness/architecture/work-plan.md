# Work plan

The big plan for the tickets: which are grouped, and in what order. Read it before you pick any work. A
ticket is a GitHub issue, named here by its number. What each status means, and how to read and set it:
[issue status](issue-status.md). Dependencies are also on each issue, under Relationships.

## How to pick work
1. If the owner names a group or a ticket, take that. Otherwise take the first group below that is not finished
   and whose "Needs" groups are all finished. A group is finished when all its issues are closed as Done.
2. Before you start, read the status of every issue in the group. If one is In progress or In review, another
   session is on it: do not take it. Take the next group instead, or ask the owner.
3. Do a group's tickets in the order listed. Set each one In progress when you start it, before you edit
   anything, and keep its status true until it is merged.
4. Groups in the same row do not need each other, but they may edit the same files. Finish one group before
   you start another, and read the row's note before two groups run side by side.
5. A ticket that waits for an owner decision (label `owner-gate`) does not start until the owner has answered.
6. If the plan and an issue's Relationships differ, Relationships are right: fix this file in the same change.
   Group numbers are labels. Do not renumber a group that has started.
7. Commit each ticket on its own: one commit per ticket, made when its checks pass. A pull request may hold several
   tickets. Plan the work that way. A change that is not a ticket gets its own commit.

## Main path

Work from the top. Row 1 comes first.

| Group | Row | Area | Tickets in order | Needs |
|---|---|---|---|---|
| G1 | 1 | Repo safety | #1 Pre-commit foundation, ruff baseline and pytest; #2 mypy in pre-push; #5 gitleaks pre-commit hook | nothing |
| G2 | 2 | Harness | #72 Code structure: layers, rules and an import check | G1 |
| G3 | 2 | Repo safety | #3 Repo guard: publishing scan; #4 Repo guard: git-state checks; #6 Policy test: stdlib imports, env allowlist, page patterns, outside URLs | G1 |
| G4 | 3 | Repo safety | #8 CI workflow: checks and unit jobs; #11 Dependabot configuration; #7 One-time history secret scan | G1, G3 |
| G5 | 4 | Harness | #17 Publish decision records D26 to D34 in decisions-2.md; #27 Harness check: documents; #30 Assistant setup document | G2, G3, G4 |
| G6 | 4 | Quality | #12 Page-logic test harness (node, vm); #13 Markers for the chart and state regions; #14 Unit tests: limits and throttle regions | G4 |
| G7 | 4 | Repo safety | #9 CI secret scan; #10 CI docker job | G3, G4 |
| G28 | 4 | Features | #71 One command to start the monitor; #81 Windows installer: Start menu shortcut that starts the monitor; #86 Stop the monitor from the page, and start it again from a link | G1 |
| G8 | 5 | Quality | #21 GridStack retirement a: the page stops using it; #23 E2E harness and launcher; #22 GridStack retirement b: server routes and vendor files | G1, G3, G4, G5, G6 |
| G9 | 5 | Harness | #29 Harness check: forms, templates, hashed requirement files; #28 Harness check: requirements and decision records; #31 Living requirements list | G4, G5 |
| G10 | 6 | Quality | #24 E2E scripted server; #25 E2E journeys that exist today; #26 E2E CI job (non-blocking) | G4, G8 |
| G11 | 7 | Features | #32 Fixed sections and the dashboard docs split; #33 Theme tokens; #18 CPU temperature collector and demo value | G2, G5, G6, G8, G10 |
| G12 | 7 | Harness | #53 Issue form and PR template; #54 CI matrix document; #55 Style standards pointer document | G2, G4, G5, G7, G8, G9, G10 |
| G13 | 8 | Features | #19 CPU temperature limit (interim label "Thermal zone"); #20 Findings carry tiles; #37 Tile state colours and cues | G5, G6, G10, G11 |
| G14 | 8 | Features | #34 Bundled pixel font and pixel layer; #35 Page shell: selects, toggles, favicon, title; #44 Range state and rendering | G3, G5, G6, G8, G10, G11 |
| G15 | 9 | Features | #38 Live row sort key; #39 Live row holds and freeze; #40 Live row visible set and overflow | G6, G10, G11, G13 |
| G16 | 9 | Features | #36 Sound and Match server move into panel headers; #45 Range gesture; #46 Custom range dialog | G6, G10, G11, G14 |
| G17 | 10 | Features | #41 Live row keys and rank storage; #42 Live row pointer drag | G11, G15 |
| G18 | 10 | Features | #43 CPU temperature tile and chart; #47 Ping details chart | G1, G6, G11, G13, G14, G15 |
| G19 | 10 | Quality | #49 E2E live row: sort, tag, hold; #15 app.py test gaps (coverage run first); #16 netmon pinger loop test | G1, G10, G13, G15 |
| G20 | 10 | Quality | #52 E2E charts and range | G8, G10, G14, G16 |
| G21 | 11 | Quality | #48 E2E shell journeys; #50 E2E live row: drag and keyboard rank; #51 E2E live row: overflow and wrap | G8, G10, G11, G14, G15, G16, G17, G18, G19 |

## After the owner's decisions

These wait for an owner decision, or for a ticket that does.

| Group | Row | Area | Tickets in order | Needs |
|---|---|---|---|---|
| G22 | 12 | Repo safety | #57 C1 rule text, widened import scope, C14 exception | G3, G5, G8 |
| G23 | 12 | Repo safety | #64 Owner GitHub settings checklist; #63 Timing tests split into a non-blocking job; #65 Ruleset on main | G4, G7 |
| G24 | 13 | Harness | #58 MCP core: pure functions; #59 MCP guard and connection state; #60 MCP hashed requirements and dependency record | G1, G4, G5, G9, G22 |
| G25 | 14 | Harness | #61 MCP stdio adapter and WebSocket client; #56 Shared assistant settings file; #62 MCP end-to-end test and docs | G3, G4, G5, G8, G24 |

## Later

Labelled later. Do them last.

| Group | Row | Area | Tickets in order | Needs |
|---|---|---|---|---|
| G26 | 15 | Repo safety | #66 ruff rules I, UP, S, BLE; #67 ruff format; #68 Node lint | G1, G3, G4, G8 |
| G27 | 15 | Repo safety | #69 Review gitleaks status before March 2027 | G1 |

## Groups in one row that name each other

Their tickets mention each other under Conflicts, so the order inside the row matters. Read both issues first.

- Row 2: G2 and G3 (#3 with #72, #6 with #72).
- Row 4: G5 and G6 (#12 with #27, #12 with #30); G5 and G7 (#9 with #27).
- Row 5: G8 and G9 (#21 with #28, #21 with #31, #22 with #28, #23 with #29).
- Row 7: G11 and G12 (#32 with #55, #33 with #55).
- Row 8: G13 and G14 (#34 with #37, #37 with #44).
- Row 9: G15 and G16 (#36 with #39).
- Row 10: G17 and G19 (#41 with #49, #42 with #49); G18 and G19 (#16 with #47, #43 with #49); G19 and G20 (#15 with #52).

## Graph

An arrow points from a group to the groups it unlocks. Arrows implied by a longer path are left out. The
table above says what each group holds.

```mermaid
flowchart LR
  G1 --> G2 & G3 & G27 & G28
  G2 --> G5
  G3 --> G4
  G4 --> G5 & G6 & G7
  G5 --> G8 & G9
  G6 --> G8
  G7 --> G12 & G23
  G8 --> G10 & G22 & G26
  G9 --> G12 & G24
  G10 --> G11 & G12
  G11 --> G13 & G14
  G13 --> G15
  G14 --> G16 & G18
  G15 --> G17 & G18 & G19
  G16 --> G20 & G21
  G17 --> G21
  G18 --> G21
  G19 --> G21
  G22 --> G24
  G24 --> G25
  classDef repo fill:#cfe0ff,stroke:#1f5fbf,color:#000
  classDef qual fill:#cdeccf,stroke:#1d7a36,color:#000
  classDef feat fill:#ffd9b8,stroke:#a14400,color:#000
  classDef harn fill:#e3d3fa,stroke:#6b35b8,color:#000
  class G1,G3,G4,G7,G22,G23,G26,G27 repo
  class G6,G8,G10,G19,G20,G21 qual
  class G11,G13,G14,G15,G16,G17,G18,G28 feat
  class G2,G5,G9,G12,G24,G25 harn
```

Blue: repo safety. Green: quality. Orange: features. Purple: harness.
