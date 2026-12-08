# Developer tools

The developer checks in `devtools/`: what each owns, its names, hooks and tests. The monitor never runs them. The monitor's modules: [modules](modules.md).

## `devtools/repo_guard.py`
- Responsibility: keeps personal, PC-specific and local-only text out of commits and pushes
  ([constraints](constraints.md) C14). A developer check: the monitor never runs it, and the image does not get
  `devtools/` (`.dockerignore`).
- Public: `main`; the rules (`judge_denylist`, `line_rules`, `name_rules`, `judge_file`, `blob_findings`,
  `added_lines`, `judge_project_table`, `judge_identity`); the choices (`choose_mode`, `choose_range`); `run_mode`;
  `read_denylist`; `report`; `make_git_runner`.
- Depends on: standard library and `git`. Portable: runs on Windows and Linux.
- Hooks: `repo-guard` (pre-commit, `--staged`) and `repo-guard-push` (pre-push, `--push`), in
  `.pre-commit-config.yaml` between `mypy` and `unit-tests`. Both: `pass_filenames: false`, `always_run: true`, no
  dependencies. CI's `checks` job runs `repo-guard-push`, and `GITHUB_ACTIONS` puts the guard in CI mode.
- Rules. A finding names the file (or short commit hash), the line and the rule. Output and notes never show matched
  text, a list entry, an address, an account or PC name, or a file name matching rule 1 or 3: such a file shows only
  `<path withheld, blob <12 hex>>` or `<short hash> <path withheld>`, and its name finding has no line.
  1. Local list: `.lrm-denylist.txt` in the home folder (`Path.home()`: `USERPROFILE` on Windows, `HOME` elsewhere).
     One regular expression per line, matched case-insensitively, so a plain word works. A `#` starts a comment
     anywhere on a line, so a pattern cannot contain `#`. Blank lines are ignored. A line that does not compile is a
     finding. A list that cannot be read, or is not UTF-8, is a finding on line 1. The repository never writes the
     list, and the list lies outside the repository. The root `.gitignore` is exempt from rule 1, name and content.
     No list: the warning `no .lrm-denylist.txt in the home folder: the owner-specific checks are off` goes to stderr.
     It alone does not fail; rules 2 to 4 still run. CI reads the list too, if it exists (CI never has it).
  2. Absolute user-folder path: `[A-Za-z]:[\\/]+Users[\\/]`, matched case-insensitively, so the backslash, escaped and
     forward-slash forms are found, and so are lower-case folder names. `C:\Windows` does not match.
  3. Account and PC name: the values of `USERNAME` and `COMPUTERNAME` read at run time, as whole words,
     case-insensitively, with regex characters escaped. Local runs only. An unset or empty value skips that name.
  4. Repository address: every `github\.com/[A-Za-z0-9-]+/live-resource-monitor` not followed by a letter, digit, `_`
     or `-` is removed before rules 1 and 3 run; `.git` and `/` still match, `-mirror` does not. Rule 2 reads the text.
  5. Messages: rules 1 to 4 apply to commit messages in local `--push`, `--range` and `--all-history` runs. CI reads
     no message.
  Binary blobs (a NUL byte in the first 8000 bytes) have no lines read; their name is still judged. Deleted staged
  files and submodule entries have no blob to read, so they are skipped.
- Git-state checks, one finding per line:
  | Check | Modes | Finding |
  |---|---|---|
  | tracked ignored files, `ls-files -ci` | staged, push, CI | `<path>: tracked file matches the ignore rules` |
  | project table, `pyproject.toml` of HEAD or the push tip | push, CI | top-level `project`, or a parse error |
  | outgoing identity, author and committer e-mail | push, `--range`, `--all-history` | `<hash>: identity: <field>` |
- Modes. `--staged`: the blobs of `git diff --cached` (the index, never the working tree); rules 1 to 4, and the
  tracked-file check on the index.
  `--push`: every blob of the tree of the pushed commit, and the messages of the outgoing commits. Refs: `--from-ref`
  and `--to-ref` win over `PRE_COMMIT_FROM_REF` and `PRE_COMMIT_TO_REF`, and both must exist to be used. Otherwise the
  first of `@{upstream}..HEAD`, `origin/main..HEAD`, then every commit reachable from HEAD. A missing ref is not an
  error and never selects CI. `--range A..B`: the added lines and message of each commit `git rev-list A..B` lists;
  a root commit is compared with the empty tree `4b825dc642cb6eb9a060e54bf8d69288fbee4904`. `--all-history`: the same
  for `git rev-list --all`. CI (`--ci`, or `GITHUB_ACTIONS` set and not empty): the tree of HEAD, rules 1, 2 and 4 only.
  CI wins over one mode flag; outside CI exactly one is needed. Two mode flags are a usage error in every case.
- Exit codes: 0 nothing found; 1 at least one finding; 2 a usage error, git cannot be started or fails, or an
  unexpected error (one line, no traceback; the message says nothing was checked). Findings go to stdout as
  `<file>:<line>: <rule>`; a file-name finding as `<label>: <rule>`; an added line of a commit as
  `<short hash> <file>:<line>: <rule>`; a message as `<short hash>:<line>: <rule>`. Notes go to stderr: the warning,
  a line with the mode, the file and commit counts, and the scanned scope (short hashes for refs and commits; the fixed
  names `@{upstream}..HEAD`, `origin/main..HEAD` or `all commits` for a fallback; `every commit of every ref`).
  Printable text (non-ASCII included) prints as written; anything else is backslash-escaped, so one finding stays one
  line.
- Change it when: a rule, mode, ref rule, output line or exit code changes. Keep [constraints](constraints.md) C14 and
  [code structure](code-structure.md) in step.

## `devtools/test_repo_guard.py`
- Responsibility: tests of `devtools/repo_guard.py`: each rule on plain values, mode and ref choices with a fake git,
  the command line on temporary repositories, and the hook, mypy and standard-library checks.
- Tests: `RuleTests`, `ListFileTests`, `ModeAndRefTests`, `ModeWithFakeGitTests`, `StagedCliTests`,
  `HistoryCliTests`, `UsageAndFailureCliTests`, `InternalErrorTests`, `TrackedIgnoredFileTests`, `ProjectTableTests`,
  `OutgoingIdentityTests`, `GitMissingTests`, `ConfigTests`.
- Depends on: `devtools/repo_guard.py` and `git`. Each git test has its own repository and a temporary home folder with
  placeholder names and identity. No test reads the owner's list or changes the real repository. A user-folder path is
  built at run time, so the file holds none.
- Run: `python -m unittest discover -s devtools -v` (pytest works too). The pre-push `unit-tests` hook runs `tests/`
  only, so run these by hand.
- Change it when: `repo_guard.py` changes. Every new rule or mode gets a test here.
