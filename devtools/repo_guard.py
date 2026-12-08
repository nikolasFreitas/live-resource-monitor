"""Repository guard: keeps personal, PC-specific and local-only text out of commits and pushes.

Standard library only. It runs as the pre-commit hook (--staged), the pre-push hook (--push) and in CI (--ci).
Findings name a file or commit, a line and a rule. A file whose name matches rule 1 or 3 shows only a withheld label.
Output and notes never show matched text, a list entry, an address, an account or PC name, or such a file name.
The rules are in devtools.md.
"""

import argparse
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

# --------------------------------------------------------------------------------------------------------------------
# Rules: pure functions on plain values. No I/O, no environment, no git, no clock.

Finding = tuple[str, int, str]  # (label, line, rule); line 0 marks a finding on the file name itself

LIST_NAME = ".lrm-denylist.txt"
GITIGNORE = ".gitignore"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
BINARY_PROBE = 8000
OFF_WARNING = f"no {LIST_NAME} in the home folder: the owner-specific checks are off"
RULE_LIST = "rule 1: local list entry"
RULE_LIST_FILE = "rule 1: list file cannot be read"
RULE_LIST_LINE = "rule 1: list line does not compile"
RULE_FILE_LIST = "rule 1: file name"
RULE_PATH = "rule 2: absolute user-folder path"
RULE_NAME = "rule 3: account or PC name"
RULE_FILE_NAME = "rule 3: file name"
USER_PATH = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]", re.IGNORECASE)  # Windows folder names are not case-sensitive
REPO_ADDRESS = re.compile(r"github\.com/[A-Za-z0-9-]+/live-resource-monitor(?![A-Za-z0-9_-])")
HUNK = re.compile(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
RULE_TRACKED = "tracked file matches the ignore rules"
PROJECT_FILE = "pyproject.toml"
RULE_PROJECT = "project table: a top-level project table would make this a package to install"
RULE_TOML = "project table: pyproject.toml does not parse as TOML"
NOREPLY_SUFFIX = "@users.noreply.github.com"
NOREPLY_COMMITTER = "noreply@github.com"
RULE_IDENTITY = {
    "author": "identity: author is not a GitHub no-reply address",
    "committer": "identity: committer is not a GitHub no-reply address",
}


def judge_denylist(text: str) -> tuple[list[re.Pattern[str]], list[Finding]]:
    """The list text: one regular expression per line, matched case-insensitively. A `#` starts a comment, and blank
    lines match nothing. A line that does not compile is a finding, so a typo cannot switch a check off silently."""
    patterns: list[re.Pattern[str]] = []
    findings: list[Finding] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        body = raw.split("#", 1)[0].strip()
        if not body:
            continue
        try:
            patterns.append(re.compile(body, re.IGNORECASE))
        except (re.error, OverflowError, RecursionError):
            findings.append((LIST_NAME, number, RULE_LIST_LINE))
    return patterns, findings


def strip_repo_address(text: str) -> str:
    """Rule 4: the repository address may hold the account name, so it is removed before rules 1 and 3 run.
    The lookahead stops a longer name, such as a mirror, from being stripped."""
    return REPO_ADDRESS.sub("", text)


def is_binary(data: bytes) -> bool:
    """A blob with a NUL byte in its first 8000 bytes is binary: no rule reads its content."""
    return b"\0" in data[:BINARY_PROBE]


def name_patterns(env: Mapping[str, str], ci: bool) -> list[re.Pattern[str]]:
    """Rule 3: USERNAME and COMPUTERNAME as whole words. None in CI. An unset or empty value is skipped."""
    if ci:
        return []
    patterns: list[re.Pattern[str]] = []
    for key in ("USERNAME", "COMPUTERNAME"):
        value = env.get(key, "")
        if value:
            patterns.append(re.compile(r"(?<!\w)" + re.escape(value) + r"(?!\w)", re.IGNORECASE))
    return patterns


def line_rules(
    text: str,
    denylist: Sequence[re.Pattern[str]] | None,
    names: Sequence[re.Pattern[str]],
) -> list[str]:
    """Return the names of the rules that one line breaks. A denylist of None switches rule 1 off for the line."""
    cleaned = strip_repo_address(text)
    hits: list[str] = []
    if denylist is not None and any(pattern.search(cleaned) for pattern in denylist):
        hits.append(RULE_LIST)
    if USER_PATH.search(text):
        hits.append(RULE_PATH)
    if any(pattern.search(cleaned) for pattern in names):
        hits.append(RULE_NAME)
    return hits


def name_rules(
    name: str,
    denylist: Sequence[re.Pattern[str]] | None,
    names: Sequence[re.Pattern[str]],
) -> list[str]:
    """Rules 1 and 3 on a file name. Rule 2 is for content only. A None list skips rule 1. A matching name is never
    shown."""
    cleaned = strip_repo_address(name)
    hits: list[str] = []
    if denylist is not None and any(pattern.search(cleaned) for pattern in denylist):
        hits.append(RULE_FILE_LIST)
    if any(pattern.search(cleaned) for pattern in names):
        hits.append(RULE_FILE_NAME)
    return hits


def path_hits(path: str, patterns: Sequence[re.Pattern[str]], names: Sequence[re.Pattern[str]]) -> list[str]:
    """Rules 1 and 3 on a path that a check prints. The root .gitignore is exempt from rule 1, as everywhere else."""
    return name_rules(path, None if path == GITIGNORE else patterns, names)


def judge_file(
    path: str,
    numbered: Sequence[tuple[int, str]],
    patterns: Sequence[re.Pattern[str]],
    names: Sequence[re.Pattern[str]],
    shown: str,
    withheld: str,
) -> list[Finding]:
    """Findings for one file: its name (rules 1 and 3), then its lines (rules 1 to 4). The root .gitignore is exempt
    from rule 1, in its name and its lines. When the name matches, every finding for the file uses the withheld label
    instead of the shown name, and the name finding has line 0."""
    name_hits = path_hits(path, patterns, names)
    denylist = None if path == GITIGNORE else patterns
    label = withheld if name_hits else shown
    found: list[Finding] = [(label, 0, rule) for rule in name_hits]
    found += [(label, number, rule) for number, text in numbered for rule in line_rules(text, denylist, names)]
    return found


def numbered_lines(text: str) -> list[tuple[int, str]]:
    """The lines of text with their 1-based numbers. Lines split at LF only, so a CR stays at the end of its line."""
    return list(enumerate(text.split("\n"), start=1))


def scan_text(
    text: str,
    denylist: Sequence[re.Pattern[str]] | None,
    names: Sequence[re.Pattern[str]],
) -> list[tuple[int, str]]:
    """Apply the line rules to every line of a commit message. Return (line, rule) pairs."""
    found: list[tuple[int, str]] = []
    for number, line in numbered_lines(text):
        found.extend((number, rule) for rule in line_rules(line, denylist, names))
    return found


def added_lines(diff: str) -> list[tuple[int, str]]:
    """The added lines of a zero-context diff of one file, as (line in the new file, text).

    Hunk line counts decide what a line is, so an added line such as `++x` or `--x` is not taken for a header.
    """
    found: list[tuple[int, str]] = []
    old_left = new_left = new_no = 0
    for line in diff.split("\n"):
        if old_left > 0 or new_left > 0:
            if line.startswith("+"):
                found.append((new_no, line[1:]))
                new_no += 1
                new_left -= 1
            elif line.startswith("-"):
                old_left -= 1
            elif line.startswith("\\"):
                continue
            else:
                old_left -= 1
                new_left -= 1
                new_no += 1
            continue
        match = HUNK.match(line)
        if match:
            old_left = int(match.group(1)) if match.group(1) is not None else 1
            new_no = int(match.group(2))
            new_left = int(match.group(3)) if match.group(3) is not None else 1
    return found


def judge_project_table(text: str | None) -> list[str]:
    """The rules that pyproject.toml breaks. None (no file) passes, because nothing can install from a missing file.
    A top-level project key, table or inline value is a finding; [tool.project] is not, it sits under tool."""
    if text is None:
        return []
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return [RULE_TOML]
    return [RULE_PROJECT] if "project" in data else []


def judge_identity(author_email: str, committer_email: str) -> list[str]:
    """The fields that are not GitHub no-reply addresses: 'author' and/or 'committer'. Compared in lower case."""
    author = author_email.lower()
    committer = committer_email.lower()
    failing: list[str] = []
    if not author.endswith(NOREPLY_SUFFIX):
        failing.append("author")
    if not (committer.endswith(NOREPLY_SUFFIX) or committer == NOREPLY_COMMITTER):
        failing.append("committer")
    return failing


def judge_identities(rows: Sequence[tuple[str, str, str]]) -> list[Finding]:
    """One finding per failing field of each (full hash, author email, committer email). Labelled with the short hash,
    and the addresses themselves are never part of a finding."""
    found: list[Finding] = []
    for sha, author, committer in rows:
        for field in judge_identity(author, committer):
            found.append((sha[:12], 0, RULE_IDENTITY[field]))
    return found


# --------------------------------------------------------------------------------------------------------------------
# Choices: pure functions. They take the parsed arguments, the environment and a ref check.


class UsageError(Exception):
    """The command line names no mode, two modes, or a range that is not A..B. The message is one line."""


def split_range(text: str) -> tuple[str, str]:
    """Split `A..B` into two refs. A ref that starts with `-` could be read as a git option, so it is refused."""
    left, sep, right = text.partition("..")
    if not sep or not left or not right or right.startswith(".") or left.startswith("-") or right.startswith("-"):
        raise UsageError("--range needs two refs written A..B")
    return left, right


def choose_mode(args: argparse.Namespace, env: Mapping[str, str]) -> str:
    """Return staged, push, range, all-history or ci.

    CI mode wins whenever GITHUB_ACTIONS is set (non-empty) or --ci is given. Otherwise exactly one mode flag is
    needed. Two mode flags are a usage error in every case.
    """
    named = [
        mode
        for mode, given in (
            ("staged", args.staged),
            ("push", args.push),
            ("range", args.range is not None),
            ("all-history", args.all_history),
        )
        if given
    ]
    if len(named) > 1:
        raise UsageError("use one mode only: --staged, --push, --range A..B or --all-history")
    if args.ci or env.get("GITHUB_ACTIONS"):
        return "ci"
    if not named:
        raise UsageError("choose a mode: --staged, --push, --range A..B or --all-history")
    if named[0] == "range":
        split_range(args.range)
    return named[0]


def push_refs(args: argparse.Namespace, env: Mapping[str, str]) -> tuple[str | None, str | None]:
    """The first and last ref of a push. Flags win over the environment, so a manual run can name refs that pre-commit
    did not set. An empty value counts as not given."""
    from_ref = args.from_ref or env.get("PRE_COMMIT_FROM_REF") or None
    to_ref = args.to_ref or env.get("PRE_COMMIT_TO_REF") or None
    return from_ref, to_ref


def choose_range(
    from_ref: str | None,
    to_ref: str | None,
    ref_exists: Callable[[str], bool],
) -> tuple[list[str], str, str | None]:
    """Return the rev-list arguments, the commit whose tree a push scans, and the fixed name of the fallback used.

    Both refs are used when both exist, and the name is None: the caller prints their short hashes, never the names.
    Otherwise the fallbacks, in order: `@{upstream}..HEAD`, `origin/main..HEAD`, then all commits. A missing ref is not
    an error and never selects CI mode.
    """
    if from_ref and to_ref and ref_exists(from_ref) and ref_exists(to_ref):
        return [f"{from_ref}..{to_ref}"], to_ref, None
    if ref_exists("HEAD"):
        for base in ("@{upstream}", "origin/main"):
            if ref_exists(base):
                return [f"{base}..HEAD"], "HEAD", f"{base}..HEAD"
    return ["HEAD"], "HEAD", "all commits"


# --------------------------------------------------------------------------------------------------------------------
# I/O: git, through one injected callable run_git(args) -> bytes, and the list file in the home folder.

GitRunner = Callable[[Sequence[str]], bytes]


class GitError(Exception):
    """git ran and failed. The message names only the git subcommand and the exit status."""


def make_git_runner(cwd: Path | None = None) -> GitRunner:
    """The default runner: git in cwd (the current folder when None), environment inherited unchanged.

    Git's own variables such as GIT_INDEX_FILE are valid inside a hook, so they are kept. A git that cannot be started
    raises GitError too, so every git failure reaches the entry point as one kind of error.
    """

    def run_git(args: Sequence[str]) -> bytes:
        try:
            done = subprocess.run(
                ["git", *args], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, check=False
            )
        except OSError as problem:
            raise GitError(f"git could not be started ({type(problem).__name__})") from None
        if done.returncode != 0:
            raise GitError(f"git {args[0]} exited with status {done.returncode}")
        return done.stdout

    return run_git


def read_denylist(home: Path) -> tuple[list[re.Pattern[str]], list[Finding], list[str]]:
    """Read the owner's list from the home folder. A missing file is a warning only. A file that cannot be read, or is
    not UTF-8, is a finding on line 1. Its lines are judged by judge_denylist."""
    try:
        data = (home / LIST_NAME).read_bytes()
    except FileNotFoundError:
        return [], [], [OFF_WARNING]
    except OSError:
        return [], [(LIST_NAME, 1, RULE_LIST_FILE)], []
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [], [(LIST_NAME, 1, RULE_LIST_FILE)], []
    patterns, findings = judge_denylist(text)
    return patterns, findings, []


def ref_exists(git: GitRunner, ref: str) -> bool:
    if not ref or ref.startswith("-"):
        return False
    try:
        git(["rev-parse", "--verify", "--quiet", ref + "^{commit}"])
    except GitError:
        return False
    return True


def short_commit(git: GitRunner, ref: str) -> str:
    """The first 12 characters of the commit that a ref names. Notes print this, and never the ref name."""
    return git(["rev-parse", "--verify", "--quiet", ref + "^{commit}"]).decode("ascii").strip()[:12]


def nul_items(data: bytes) -> list[str]:
    return [item.decode("utf-8", "surrogateescape") for item in data.split(b"\0") if item]


def staged_files(git: GitRunner) -> list[tuple[str, str]]:
    """(path, blob id) of the staged files that are added, modified or type-changed. Deleted files have no blob, and a
    submodule entry (mode 160000) names a commit, not a blob, so both are skipped."""
    items = nul_items(
        git(["diff", "--cached", "--raw", "-z", "--no-abbrev", "--no-renames", "--diff-filter=ACMT"])
    )
    files: list[tuple[str, str]] = []
    for position in range(0, len(items) - 1, 2):
        fields = items[position].split()  # raw line: ":<old mode> <new mode> <old id> <new id> <status>"
        if fields[1] != "160000":
            files.append((items[position + 1], fields[3]))
    return files


def tree_blobs(git: GitRunner, rev: str) -> list[tuple[str, str]]:
    """(path, blob id) for each blob in the tree of rev. Submodule entries are skipped."""
    blobs: list[tuple[str, str]] = []
    for entry in git(["ls-tree", "-r", "-z", "--full-tree", rev]).split(b"\0"):
        if not entry:
            continue
        meta, _, path = entry.partition(b"\t")
        fields = meta.decode("ascii").split()
        if fields[1] == "blob":
            blobs.append((path.decode("utf-8", "surrogateescape"), fields[2]))
    return blobs


def commits(git: GitRunner, rev_args: Sequence[str]) -> list[tuple[str, list[str]]]:
    """(commit, parents) for each commit that rev-list lists, in git's order."""
    listed: list[tuple[str, list[str]]] = []
    for line in git(["rev-list", "--parents", *rev_args]).decode("ascii").splitlines():
        sha, *parents = line.split()
        listed.append((sha, parents))
    return listed


def diff_base(parents: Sequence[str]) -> str:
    """What a commit's diff starts from: its first parent, or the empty tree for a root commit."""
    return parents[0] if parents else EMPTY_TREE


def changed_paths(git: GitRunner, sha: str, parents: Sequence[str]) -> list[str]:
    """Paths a commit adds, modifies or changes the type of, against its first parent."""
    return nul_items(git(["diff", "--name-only", "-z", "--no-renames", "--diff-filter=ACMT", diff_base(parents), sha]))


def file_patch(git: GitRunner, sha: str, parents: Sequence[str], path: str) -> str:
    """The zero-context diff of one file in a commit, as text even where .gitattributes marks it -diff or binary. The
    pathspec is literal, so no name is read as a pattern, and no header is parsed: the name comes from changed_paths,
    as git gives it. scan_commits skips the lines of a real binary blob."""
    data = git(
        [
            "diff",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--text",
            "--no-renames",
            "-U0",
            diff_base(parents),
            sha,
            "--",
            ":(top,literal)" + path,
        ]
    )
    return data.decode("utf-8", "surrogateescape")


def commit_blob(git: GitRunner, sha: str, path: str) -> bytes:
    """The content of path in commit sha. A submodule entry is not a blob and has no lines, so it reads as empty."""
    if git(["cat-file", "-t", f"{sha}:{path}"]).strip() != b"blob":
        return b""
    return git(["cat-file", "blob", f"{sha}:{path}"])


def commit_message(git: GitRunner, sha: str) -> bytes:
    """The raw message: everything after the first blank line of the commit object."""
    return git(["cat-file", "commit", sha]).partition(b"\n\n")[2]


# --------------------------------------------------------------------------------------------------------------------
# Scans: each reads its objects through git and judges them with the rules above.


def blob_findings(
    path: str,
    blob: str,
    data: bytes,
    patterns: Sequence[re.Pattern[str]],
    names: Sequence[re.Pattern[str]],
) -> list[Finding]:
    """Findings for one blob. A binary blob has no lines to read, but its name is still judged."""
    numbered = [] if is_binary(data) else numbered_lines(data.decode("utf-8", "surrogateescape"))
    return judge_file(path, numbered, patterns, names, shown=path, withheld=f"<path withheld, blob {blob[:12]}>")


def scan_staged(
    git: GitRunner, patterns: Sequence[re.Pattern[str]], names: Sequence[re.Pattern[str]]
) -> tuple[list[Finding], int]:
    """Staged mode: the index, never the working tree."""
    found: list[Finding] = []
    count = 0
    for path, blob in staged_files(git):
        found += blob_findings(path, blob, git(["cat-file", "blob", blob]), patterns, names)
        count += 1
    return found, count


def scan_tree(
    git: GitRunner, rev: str, patterns: Sequence[re.Pattern[str]], names: Sequence[re.Pattern[str]]
) -> tuple[list[Finding], int]:
    """Every blob in the tree of rev, read from git."""
    found: list[Finding] = []
    count = 0
    for path, blob in tree_blobs(git, rev):
        found += blob_findings(path, blob, git(["cat-file", "blob", blob]), patterns, names)
        count += 1
    return found, count


def scan_commits(
    git: GitRunner,
    rev_args: Sequence[str],
    patterns: Sequence[re.Pattern[str]],
    names: Sequence[re.Pattern[str]],
    with_diffs: bool,
) -> tuple[list[Finding], int]:
    """The messages of the listed commits, and with with_diffs the added lines of each file they change."""
    found: list[Finding] = []
    count = 0
    for sha, parents in commits(git, rev_args):
        count += 1
        short = sha[:12]
        if with_diffs:
            for path in changed_paths(git, sha, parents):
                binary = is_binary(commit_blob(git, sha, path))
                numbered = [] if binary else added_lines(file_patch(git, sha, parents, path))
                found += judge_file(
                    path,
                    numbered,
                    patterns,
                    names,
                    shown=f"{short} {path}",
                    withheld=f"{short} <path withheld>",
                )
        message = commit_message(git, sha).decode("utf-8", "surrogateescape")
        found += [(short, number, rule) for number, rule in scan_text(message, patterns, names)]
    return found, count


def index_blob(git: GitRunner, path: str) -> str:
    """The blob id of one index entry. `ls-files -s` prints `<mode> <blob> <stage>`, a tab, then the path."""
    fields = git(["ls-files", "-s", "-z", "--", ":(top,literal)" + path]).split(b"\t", 1)[0].split()
    if len(fields) < 2:
        raise GitError("git ls-files found no index entry")
    return fields[1].decode("ascii")


def scan_tracked(
    git: GitRunner,
    patterns: Sequence[re.Pattern[str]],
    names: Sequence[re.Pattern[str]],
) -> list[Finding]:
    """Tracked files that the ignore rules match, across the whole repository, from any folder: paths come from the
    root. A path that rule 1 or 3 would withhold shows its blob label."""
    found: list[Finding] = []
    for path in nul_items(git(["ls-files", "-z", "-ci", "--exclude-standard", "--full-name", "--", ":/"])):
        if path_hits(path, patterns, names):
            label = f"<path withheld, blob {index_blob(git, path)[:12]}>"
        else:
            label = path
        found.append((label, 0, RULE_TRACKED))
    return found


def project_entry(git: GitRunner, rev: str) -> tuple[str, str] | None:
    """(object type, object id) of pyproject.toml in the tree of rev, or None when that tree has no such file."""
    for entry in git(["ls-tree", "-z", "--full-tree", rev, "--", PROJECT_FILE]).split(b"\0"):
        meta, _, path = entry.partition(b"\t")
        if path == PROJECT_FILE.encode("ascii"):
            fields = meta.decode("ascii").split()
            return fields[1], fields[2]
    return None


def scan_project_table(git: GitRunner, rev: str) -> list[Finding]:
    """The project table in the tree of rev: HEAD in CI, the tip of a push. The working tree is never read."""
    entry = project_entry(git, rev)
    if entry is None:
        return []
    kind, blob = entry
    if kind != "blob":
        return [(PROJECT_FILE, 0, RULE_TOML)]
    try:
        text = git(["cat-file", "blob", blob]).decode("utf-8-sig")
    except UnicodeDecodeError:
        return [(PROJECT_FILE, 0, RULE_TOML)]
    return [(PROJECT_FILE, 0, rule) for rule in judge_project_table(text)]


def scan_identities(git: GitRunner, rev_args: Sequence[str]) -> list[Finding]:
    """The author and committer of each commit the arguments list, merges included. The addresses are read and judged
    here, and never printed. An empty range gives no rows."""
    text = git(["log", "-z", "--format=%H%x00%ae%x00%ce", *rev_args]).decode("utf-8", "surrogateescape")
    fields = text.split("\0")
    if fields[-1] == "":
        fields.pop()
    if len(fields) % 3:
        raise GitError("git log output could not be read")
    rows = [(fields[i], fields[i + 1], fields[i + 2]) for i in range(0, len(fields), 3)]
    return judge_identities(rows)


def scan_git_state(
    git: GitRunner,
    mode: str,
    tree_rev: str,
    identity_args: Sequence[str] | None,
    patterns: Sequence[re.Pattern[str]],
    names: Sequence[re.Pattern[str]],
) -> list[Finding]:
    """The three git-state checks, each in the modes its ticket names: tracked ignored files (staged, push, CI), the
    project table (push, CI) and the outgoing identities (push, range, all-history). identity_args is None elsewhere."""
    found: list[Finding] = []
    if mode in ("staged", "push", "ci"):
        found += scan_tracked(git, patterns, names)
    if mode in ("push", "ci"):
        found += scan_project_table(git, tree_rev)
    if identity_args is not None:
        found += scan_identities(git, identity_args)
    return found


def run_mode(
    mode: str,
    args: argparse.Namespace,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    run_git: GitRunner | None = None,
) -> tuple[list[Finding], list[str]]:
    """Run one mode. Return the findings and the notes to print (warnings and a summary). Git errors propagate."""
    environ = os.environ if env is None else env
    folder = Path.home() if home is None else home
    git = make_git_runner() if run_git is None else run_git
    patterns, found, notes = read_denylist(folder)
    names = name_patterns(environ, ci=mode == "ci")
    files = commit_count = 0
    tree_rev = "HEAD"
    identity_args: list[str] | None = None
    if mode == "staged":
        scope = "the index"
        scanned, files = scan_staged(git, patterns, names)
    elif mode == "ci":
        scope = "tree of HEAD"
        scanned, files = scan_tree(git, "HEAD", patterns, names)
    elif mode == "push":
        from_ref, to_ref = push_refs(args, environ)
        rev_args, to_commit, fallback = choose_range(from_ref, to_ref, lambda ref: ref_exists(git, ref))
        if fallback is None:
            span = f"{short_commit(git, str(from_ref))}..{short_commit(git, str(to_ref))}"
        else:
            span = fallback
        scope = f"tree of {short_commit(git, to_commit)}, listed {span}"
        tree_rev = to_commit
        identity_args = rev_args
        scanned, files = scan_tree(git, to_commit, patterns, names)
        more, commit_count = scan_commits(git, rev_args, patterns, names, with_diffs=False)
        scanned += more
    elif mode == "range":
        base, tip = split_range(args.range)
        scope = f"commits {short_commit(git, base)}..{short_commit(git, tip)}"
        identity_args = [args.range]
        scanned, commit_count = scan_commits(git, [args.range], patterns, names, with_diffs=True)
    else:
        scope = "every commit of every ref"
        identity_args = ["--all"]
        scanned, commit_count = scan_commits(git, ["--all"], patterns, names, with_diffs=True)
    found += scanned
    found += scan_git_state(git, mode, tree_rev, identity_args, patterns, names)
    notes.append(f"{mode} mode: {files} files and {commit_count} commits checked ({scope})")
    return found, notes


# --------------------------------------------------------------------------------------------------------------------
# Output: the only place that prints. Findings go to stdout; notes, warnings and errors go to stderr.


def as_printed(text: str) -> str:
    """The text as written: printable characters, non-ASCII included, stay as they are. Anything else (control
    characters, line breaks, escape sequences, undecodable bytes) becomes a backslash escape, so a finding stays one
    line and no terminal control code gets through."""
    return "".join(char if char.isprintable() else char.encode("unicode_escape").decode("ascii") for char in text)


def format_finding(finding: Finding) -> str:
    """`<label>:<line>: <rule>`, or `<label>: <rule>` for a file-name finding (line 0), through as_printed."""
    label, line, rule = finding
    return as_printed(f"{label}:{line}: {rule}" if line else f"{label}: {rule}")


def say(message: str) -> None:
    """A note, warning or error, on stderr, through as_printed."""
    print(as_printed(f"repo guard: {message}"), file=sys.stderr)


def report(found: Sequence[Finding], notes: Sequence[str]) -> None:
    """The notes on stderr, then one line per finding on stdout."""
    for note in notes:
        say(note)
    for finding in found:
        print(format_finding(finding))


# --------------------------------------------------------------------------------------------------------------------
# Entry: command line, and the exit code.


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo_guard.py",
        usage="%(prog)s (--staged | --push | --range A..B | --all-history | --ci) [options]",
        description="Scan for personal and local-only text. Exit 0 when nothing is found, 1 when something is, "
        "2 on a usage error or when git cannot be used.",
    )
    parser.add_argument("--staged", action="store_true", help="scan the staged files (the index)")
    parser.add_argument("--push", action="store_true", help="scan the tree and messages of the pushed refs")
    parser.add_argument("--range", metavar="A..B", help="scan the added lines and messages of commits A..B")
    parser.add_argument("--all-history", action="store_true", help="scan every commit of every ref")
    parser.add_argument("--ci", action="store_true", help="CI mode: tree of HEAD, rules 1, 2 and 4 only")
    parser.add_argument("--from-ref", metavar="REF", help="push: first ref (wins over PRE_COMMIT_FROM_REF)")
    parser.add_argument("--to-ref", metavar="REF", help="push: last ref (wins over PRE_COMMIT_TO_REF)")
    return parser


def check(argv: Sequence[str] | None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as stop:  # argparse: 0 for --help, 2 for a bad option
        return stop.code if isinstance(stop.code, int) else 2
    try:
        mode = choose_mode(args, os.environ)
    except UsageError as problem:
        say(str(problem))
        return 2
    try:
        found, notes = run_mode(mode, args)
    except GitError as problem:
        say(f"{problem}; nothing was checked")
        return 2
    report(found, notes)
    return 1 if found else 0


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)  # absent on test doubles such as io.StringIO
        if reconfigure is not None:
            reconfigure(errors="backslashreplace")  # a console that cannot encode a character must not crash
    try:
        return check(argv)
    except Exception as problem:  # never a traceback: a traceback can show local paths
        say(f"internal error {type(problem).__name__}: nothing was checked")
        return 2


if __name__ == "__main__":
    sys.exit(main())
