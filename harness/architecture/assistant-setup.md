# Assistant setup

How an AI assistant works in this repository. Rules about the code are in constraints.md, and its structure rules
are in code-structure.md. These rules apply to any assistant.

## Files
| File | In the repository | Purpose |
|---|---|---|
| AGENTS.md | yes | rules, links, the verify rule |
| CLAUDE.md | yes | imports AGENTS.md |
| CLAUDE.local.md | no (ignored) | personal notes |
| harness/architecture/assistant-setup.md | yes | this page |

## Commands an assistant may run
Each command is written out where it is owned, in testing.md. This list says which ones an assistant may run.
- Windows unit tests: [testing.md, Windows tests](testing.md#windows-tests). The suite includes live pings
  (LiveNetmonTests). Say so when you run it.
- A demo run on a free port: [testing.md, Demo mode for UI checks](testing.md#demo-mode-for-ui-checks). Stop it
  as the document says.
- The page script syntax check, which needs Node.js: the syntax check block in
  [testing.md, Windows tests](testing.md#windows-tests).
- Container tests, if Docker is available: [testing.md, Container tests](testing.md#container-tests).

## Cautions for an assistant
- Use `--port 0` or another free port for a demo run; a monitor may already run on 8765. Stop only the processes
  and containers you started ([testing.md, Cautions](testing.md#cautions)).
- Run no load or stress tests, above all while a game is running ([testing.md, Cautions](testing.md#cautions)).
- Pass `--config` with a temporary path when you run the real monitor ([testing.md, Cautions](testing.md#cautions)).
- Never run the finder's capture or elevate on the user's behalf ([testing.md, Cautions](testing.md#cautions);
  [C2](constraints.md#c2-no-admin-rights-never-elevate)).
- No handle to the game process, no injection or hooking, no reading its memory or files
  ([C3](constraints.md#c3-never-touch-the-game-process)).
- Do not skip or loosen a test because it fails ([testing.md, Windows tests](testing.md#windows-tests)).
- Do not report an item under "Never verified" as working ([testing.md, Never verified](testing.md#never-verified)).
- Do not add network traffic beyond what [C6](constraints.md#c6-send-only-what-monitoring-needs) lists.
- Do not write personal or local detail into a published file
  ([C14](constraints.md#c14-nothing-personal-or-specific-to-one-pc-in-the-repository)). A local check of names and
  addresses runs outside the repository, and CI cannot check names.
- Commit, push, publish or post only when the person you work for asks.

A timing test can fail on a busy PC. Rerun it on a quiet one before deciding that the code is wrong
([testing.md, Windows tests](testing.md#windows-tests)).
