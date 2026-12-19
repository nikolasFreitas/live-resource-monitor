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
- A manual check of the page in a browser, with agent-browser: [Manual browser checks](#manual-browser-checks).

## Manual browser checks
Every manual check of the page in a browser uses agent-browser: the rows of the
[browser checklist](testing.md#browser-checklist) and any other check of the page by hand. It does not replace
automated tests: automated end-to-end tests are planned ([work plan](work-plan.md)). If agent-browser cannot do a row
of the checklist, say which row was not done: it stays unverified.
- What it is: a command-line tool on the PC, not a project dependency. Never add it to the repository, a
  requirements file, CI or a test.
- Install: from npm, package agent-browser (Apache-2.0, source vercel-labs/agent-browser on GitHub), the version
  the owner approved, if it is not already installed: `npm install -g agent-browser@<version>`, about 50 MB installed.
  An install or upgrade is a download: ask the owner first, naming the version, source and size. Do not run
  `agent-browser install` (it downloads a browser) or `agent-browser upgrade`. Use the installed Edge or Chrome
  through `AGENT_BROWSER_EXECUTABLE_PATH` or `--executable-path`.
- Run: start the demo on a free port ([testing.md, Demo mode](testing.md#demo-mode-for-ui-checks)), never 8765
  (except the case that needs the owner's OK, below) and never the owner's running monitor. Set
  `AGENT_BROWSER_EXECUTABLE_PATH` to the installed browser in the same command as each call, since each call may start a
  new shell. Use a session of your own and a visible window:
  `agent-browser --session <name> --headed open http://127.0.0.1:<port>/`. Then, with the same `--session <name>`:
  `snapshot -i`, `click @<ref>`, `set viewport <w> <h>`, `console`, `errors`, `network requests`, `screenshot`.
- If the browser exits at once with "Chrome exited early ... without a DevTools endpoint", the assistant's command
  environment probably stops it: ask the owner to run the check from their own terminal. Never add `--no-sandbox`.
- Unchecked: `--allowed-domains 127.0.0.1` would keep the browser on the monitor's host, but it is not yet checked
  with the monitor's port and WebSocket. Use it only after the owner has checked it.
- Never use `--auto-connect` or `--profile`, and never `--cdp` to a browser you did not start: they reach the owner's
  own browser and sign-ins.
- Clean up: `agent-browser --session <name> close`, stop the demo you started (Ctrl+C, or by its process id if it has
  no terminal), and delete screenshots and recordings. Keep them outside the repository: they can show details of the PC
  ([C14](constraints.md#c14-nothing-personal-or-specific-to-one-pc-in-the-repository)).
- Only with the owner's OK, each time: anything, such as an installer, that changes the real Start menu, Desktop or
  registry, or starts a monitor on 8765. Run it only when nothing listens on 8765, then remove what the installer or the
  monitor made and check that it is gone.
- The owner's own checks: what the automation browser does not show, such as the browser's prompt before a link
  starts a program, console windows opening and closing, and a double-click. The items under
  [testing.md, Never verified](testing.md#never-verified) stay unverified until checked by hand.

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
