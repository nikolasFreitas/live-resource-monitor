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

## `devtools/harness_check.py`
- Responsibility: keeps the harness documents to the rules a script can read: line limits, internal ids, backticked
  paths, links and anchors, the assistant files, the spec form, pull request template, hashed requirement files, the
  requirement table, decision records and the base comparison
  ([keeping these documents true](index.md#keeping-these-documents-true)). A developer check: the monitor never runs it.
- Public: `main`, which reads `GITHUB_BASE_REF` from `environ`; the rules `rule_a` to `rule_k` and `rule_map`; the
  helpers `split_lines`, `fence_mask`, `line_limit`, `map_targets`, `document_set`, `path_tokens`, `link_targets`,
  `resolve_link`, `requested_paths`, `heading_slug`, `heading_anchors`, `resolve_pattern`; `Tree`, the one class that
  reads the disk, which keeps folder listings and heading anchors between calls;
  `check_root(root, base_ref, run, notes)`, which reads the documents through `Tree` and gives the rules plain values;
  `check_requirements`, `check_base`, `run_git` (rules I to K).
- Constants: `INDEX_LINE_LIMIT` 110 (`index.md`); `LONG_LINE_LIMIT` 220 for `LONG_DOCUMENTS` (`limits.md`,
  `protocol.md`, `modules.md`, `data-sources.md`, `testing.md`, `devtools.md`); `DEFAULT_LINE_LIMIT` 160 for the other
  documents of the set; `AGENTS_LINE_LIMIT` 15; `EXTENSIONS`, the file extensions rule C checks; `SPEC_FORM`,
  `SPEC_FORM_IDS`, `PR_TEMPLATE`, `PR_TEMPLATE_LINES`, `HASHED_REQUIREMENT_FILES`, `HASH_OPTION` and
  `REQUIREMENT_COMMENT`, the names of rules F to H, and `REQUIREMENTS`, `REQUIREMENT_HISTORY`, `DECISION_FILES`,
  `ROW_ID`, `TEST_FOLDERS`, `DATE_SHAPE`, `DECISION_PREFIX`, `GIT_TIMEOUT` and the names of rules I to K. The "Line
  limits" bullet at the end of [index](index.md#keeping-these-documents-true) must name the same numbers; a test checks
  it.
- Rules. The document set is `index.md`, each document its document map links to, then `AGENTS.md`, `CLAUDE.md` and
  `README.md`. Rules A and B read every line. Rules C and D skip fenced code blocks, where a `#` line is no heading;
  rule E skips a link inside a fence. Rules A to K are pure: they judge plain values and open no file. A finding names
  the file, the line and the rule.
  - A. Line limits in physical lines: a CRLF is one break, and a last line without a break counts. The finding sits
    on the first line over the limit. A required document that is missing, and a document of the set that is not
    UTF-8, is an A finding on line 1. `index.md` needs a document map link: without one, the finding on line 1 reads
    `no document map links`. A leading byte-order mark is removed before reading.
  - B. Internal ids: the ticket prefixes R, F, H, EG and GC followed by a digit, and the decision-log word in
    capitals. Case-sensitive, and a prefix inside a longer word does not match.
  - C. A backticked token with a slash, no space, colon or `<`, not at the start, and ending in a slash or a listed
    extension, is a path from the project root. A slash at the end means a folder, otherwise a file; a `*` makes a
    glob, which must match one. Names compare exactly.
  - D. A link with a scheme is never fetched. Links are inline `](target)` links and reference definitions
    `[label]: target` (up to three leading spaces); a link inside an inline code span is not one. Another link
    resolves from the folder of its document, or from the root after a slash, with the exact case: a missing file, or
    one differing only in case, is a finding. A `#anchor` must equal a heading slug of that file: lower case, every
    character except letters, digits, spaces, hyphens and underscores removed, spaces to hyphens, repeats numbered
    `-1`, `-2`. Not read: setext (underlined) headings. A protocol-relative `//host/x` link is taken as a root path.
  - E. `AGENTS.md` has at most 15 lines, and links `assistant-setup.md` once that file exists; a link in a fence does
    not count. `CLAUDE.md` has the line `@AGENTS.md`. A missing `AGENTS.md` or `CLAUDE.md` is an A finding, and a map
    link to a missing file is a D finding.
  - F. Spec form `spec.yml` in `.github/ISSUE_TEMPLATE`: its `id` values are the 13 spec fields, in order.
  - G. Pull request template `pull_request_template.md` in `.github`: its five reviewer lines are present.
  - H. `requirements-mcp.txt` and `requirements-e2e.txt`: each requirement has `==` and a `--hash=sha256:` option.
    As pip reads the file, a `#` line never joins, and a trailing ` #` comment is removed before the tests.
  - I. `requirements.md`: the rows of a requirement table are read. In any other barred table, a row is read when it
    names an id anywhere in its text (`C`, `G` or `NG` and digits, or `RQ-`, letters, `-`, digits; any case; no letter
    or digit before it; after the digits of a `C`, `G` or `NG` id, no letter, no digit and no dot followed by a digit;
    after the digits of an `RQ` id, no digit), or when its first cell is an id (read bare, after `*`, `_`, backticks and
    spaces are removed). A decorated id is a finding, "an id is written bare". A row that names an id but is not a
    requirement row, and the header of a table that names one, is a finding, "a row that names an id must be a
    requirement row". Ids in prose lines and in fenced blocks are not read; a requirement row may name ids in its later
    cells. A requirement table is led by `Id` or `Identifier` (any case), unless it has two header cells; or it has five
    cells whose cells 2 to 5 equal the required ones (any case). Its header must be `| Id | Statement or pointer |
    Status | Source | Verified by |`; a header that differs is a finding, and its rows are still read. In a row, a bar
    written `\|` stays in its cell and any other bar ends it. A line that holds an unescaped bar outside its code spans
    must start with `|`: prose writes a bar in backticks. A table runs to the next blank line. A heading right after its
    rows is a finding, "a blank line must follow a table": GitHub ends the table there, so this case is stricter than
    GitHub. A bar-less line, or the header of another table, right after the rows is a finding too: GitHub reads both as
    rows, and the message says so. A line that starts with `|` outside every table, after a blank line, is a finding; a
    bar-free line after a blank line is prose. A backtick fence whose info string holds a backtick is not a fence. Each
    row has five cells, a unique valid id and a valid status. A statement that does not start `Pointer:` holds no digit,
    and a C, G or NG statement is its home title; a retired or superseded-by row skips both. A source names a map
    document or a decision: `D<n>` with no leading zero, and `D0` does not exist. A verified-by entry is a test; a
    `planned:` path (not on a built row; no `..` part, not a folder, and under tests, devtools, e2e or lrm_mcp/tests
    once normalised); a by-hand heading of testing.md; `review`; or ids, which count only beside a test, a by-hand
    heading or review. A built row needs one of the three. Parentheses hold notes, nested ones too, which are not read,
    except in a by-hand entry; a `;` splits entries only outside them, and unbalanced parentheses are a finding.
  - J. `decisions.md` then `decisions-2.md`: a `## ` heading that starts with D and a digit must be `## D<n>. <title>`,
    with n from 1 and no leading zero. `## D35 Title`, `## D35.Title`, `## D0. Zero` and `## D035. Title` are findings
    on their lines, and their records' Status lines are still read; a malformed heading's number still counts in the
    sequence, so the next good heading is not reported as out of order. The numbers count up from D1 across both
    files. A line whose text starts with status: in another case, or not at column 0 (for example a line `status: done`
    or `  Status: built`), is a finding. A `Status:` line, the last non-blank line of its record, reads `built`,
    `decided, not built`, or `superseded by D<n>` naming a record that exists.
  - K. On a pull request (`GITHUB_BASE_REF` set), `origin/<base>` is read with git. Its `requirements.md` is listed
    with `git ls-tree --name-only`: an empty listing means the file is absent, so there are no base ids; a git call
    that fails is a K finding on line 1, and never reads as every id new. No id may vanish, and a deleted
    `requirements.md` removes every id. A changed statement, pointer or closing status (superseded, retired, or
    superseded by an id) needs more dated bullets under its `## <id>` heading in `requirements-history.md` than the
    base has. A dated bullet is a top-level `- ` item whose text starts with a real ISO date, followed by the end of
    the line, a space, a comma or a full stop; nested items and other date forms do not count.
- Exit codes: 0 with no finding (stdout empty); 1 with at least one finding, one line each, sorted by file, line and
  rule; 2 for a usage error, as argparse gives it. Notes go to stderr.
- Depends on: standard library, and `git` for rule K on a pull request only. It reads the files under `--root`
  (default: the repository), runs git only when `GITHUB_BASE_REF` is set, and opens no socket. Windows and Linux give
  the same result, because names compare exactly.
- Hooks: none. CI's `checks` job runs it as the step `Harness check`, after `Developer tool tests`; it is not in
  `.pre-commit-config.yaml`.
- Change it when: a rule, a limit, a document of the set, a listed extension or an exit code changes. Keep the
  "Line limits" bullet of [index](index.md#keeping-these-documents-true) and [testing](testing.md#document-checks) in step.

## `devtools/test_harness_check.py`
- Responsibility: tests of `devtools/harness_check.py`: each rule on good and bad inputs, the document set and map, the
  reader `Tree` on folder trees, the command line, the constants against the index bullet, the stdlib-only imports, and
  the default root, and the project's requirement files.
- Tests: `LineLimitTests` (A), `SetTests` (the document set, missing and non-UTF-8 documents, map links), `MapTests`
  (the document map), `InternalIdTests` (B), `BacktickedPathTests` (C), `LinkTests` (D: slugs, anchors, reference
  definitions, code spans, no fetch), `TreeTests` (the reader and the byte-order mark), `AssistantFileTests` (E),
  `SpecFormTests` (F), `PullRequestTemplateTests` (G), `HashedRequirementTests` (H), `RequirementTableTests` (I),
  `CellSplitTests` (escaped bars in table cells),
  `DecisionRecordTests` (J), `RequirementDiffTests` (K, a fake git runner), `MissingFileTests`, `EndToEndRuleTests`
  (one planted fault per rule, through `check_root`), `CommandLineTests`, `ConstantsTests`, `StandardLibraryTests`,
  `RealRepositoryTests`, `LandedRequirementTests` (the project's requirement files: the table, its ids, statuses,
  statements and pointers, Verified by and Source cells, the history format, the non-goal ids, the line limits and
  the internal ids), `VerifiedByTests` (rule I's Verified by cell) and `DatedBulletTests` (rule K).
- Depends on: `devtools/harness_check.py`. Most rule tests pass plain values from a fake listing; the `FixtureCase`
  classes (`SetTests`, `TreeTests`, `CommandLineTests`, `EndToEndRuleTests`, `SpecFormTests`,
  `PullRequestTemplateTests`, `HashedRequirementTests`, `RequirementTableTests`, `DecisionRecordTests`,
  `RequirementDiffTests`, `MissingFileTests`) use small folder trees in a temporary folder. `ConstantsTests`
  reads `index.md`, `StandardLibraryTests` reads the script's source, `RealRepositoryTests` reads no document, and
  `LandedRequirementTests` reads the project's requirement files through the checker's own readers. No test runs
  the whole check on the project: CI's `Harness check` step does. No test uses the network: the link test makes
  every socket and HTTP call fail. No test in this file runs git: rule K's tests pass a fake runner or patch
  `subprocess.run`.
- Run: `python -m pytest devtools -v -rs`. CI's `Developer tool tests` step runs it; the unit-tests hook does not.
- Change it when: `harness_check.py` changes. Every new rule, limit or document rule gets a test here.
