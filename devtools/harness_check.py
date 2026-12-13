"""Harness check: the rules of the harness documents that a script can read.

Standard library only. It reads files under the project root and nothing else: no network, no subprocess, no socket.
Run from the project root as `python devtools/harness_check.py`; `--root FOLDER` checks another folder (the tests do).
Rules: A line limits and the document map, B internal ids, C backticked paths, D links and anchors, E AGENTS.md and
CLAUDE.md, F the spec form, G the pull request template, H the hashed requirement files. A finding prints
`<file>:<line>: <rule> <reason>`; exit 0 when there is none, 1 otherwise. The rules are in devtools.md.

The rules are pure: each takes text, and facts or anchors that the caller collected. check_root reads the documents
and looks up each path they name, and check_text_files reads the spec form, the pull request template and the hashed
requirement files; Tree is the one class that reads the disk.
"""

import argparse
import fnmatch
import itertools
import os
import posixpath
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

# --------------------------------------------------------------------------------------------------------------------
# Constants. The "Line limits" bullet at the end of index.md must name the same numbers; a test checks it.

ARCHITECTURE = "harness/architecture/"
INDEX_DOCUMENT = ARCHITECTURE + "index.md"
ASSISTANT_SETUP = ARCHITECTURE + "assistant-setup.md"
AGENTS = "AGENTS.md"
CLAUDE = "CLAUDE.md"
README = "README.md"
FIXED_DOCUMENTS = (AGENTS, CLAUDE, README)
REQUIRED_DOCUMENTS = (INDEX_DOCUMENT, *FIXED_DOCUMENTS)
MAP_HEADING = "## Document map"
INDEX_LINE_LIMIT = 110
LONG_LINE_LIMIT = 220
DEFAULT_LINE_LIMIT = 160
AGENTS_LINE_LIMIT = 15
LONG_DOCUMENTS = frozenset(
    ARCHITECTURE + name for name in ("limits.md", "protocol.md", "modules.md", "data-sources.md", "testing.md")
)
EXTENSIONS = (".py", ".md", ".js", ".html", ".json", ".yml", ".yaml", ".toml", ".txt", ".cfg")
ID_PATTERN = re.compile(r"\b(R|F|H|EG|GC)-\d")
# The decision-log word is spelled in two parts here, so that this file holds no match of rule B itself.
LOG_WORD_PATTERN = re.compile(r"\b" + "DEC" + "ISIONS" + r"\b")
SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
BACKTICK = re.compile(r"`([^`]+)`")
CODE_SPAN = re.compile(r"(`+).+?\1")
LINK_TARGET = re.compile(r"\]\(([^)]*)\)")
REFERENCE_DEFINITION = re.compile(r"^ {0,3}\[[^\]]+\]:\s*(<[^>]*>|\S+)")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
HEADING = re.compile(r"#{1,6}(?=\s|$)(.*)")
CLOSING_HASHES = re.compile(r"\s+#+\s*$")
SPEC_FORM = ".github/ISSUE_TEMPLATE/spec.yml"
SPEC_FORM_IDS = (
    "context", "scope", "behaviour", "acceptance", "tests", "documents", "dependencies", "edge_cases", "constraints",
    "requirements", "privacy", "verification", "decisions",
)
PR_TEMPLATE = ".github/pull_request_template.md"
PR_TEMPLATE_LINES = (
    "Spec: #<issue number>. Requirement ids this change touches: <ids, or none>.",
    "- [ ] Each test the spec names exists and passes.",
    "- [ ] Each id the spec names is in the requirements list or the decision records.",
    "- [ ] Each document the spec names is changed in this pull request.",
    "- [ ] What was not verified is stated below.",
)
HASHED_REQUIREMENT_FILES = ("requirements-mcp.txt", "requirements-e2e.txt")
HASH_OPTION = "--hash=sha256:"
REQUIREMENT_COMMENT = re.compile(r"(^|\s+)#.*$")
REPO_ROOT = Path(__file__).resolve().parent.parent

# What the rules receive. Plain values only.
Finding = tuple[str, int, str, str]  # (file, line, rule letter, reason); file names use `/`
Entry = tuple[str, str]  # (project path in the exact case on disk, "file" or "dir")
Found = tuple[tuple[Entry, ...], tuple[Entry, ...]]  # (exact matches, matches that differ only in case)
Facts = Mapping[str, Found]  # what the project holds under each path that the documents name
Anchors = Mapping[str, frozenset[str]]  # the heading anchors of each file that a link names
Listing = Callable[[str], list[str] | None]  # the names in a project folder, or None when it is no folder

# --------------------------------------------------------------------------------------------------------------------
# Rules A and B, and the document map: pure functions on text.


def split_lines(text: str) -> list[str]:
    """The physical lines. A break is LF, so CRLF counts once, and a last line without a break still counts."""
    if not text:
        return []
    parts = text.split("\n")
    if text.endswith("\n"):
        parts.pop()
    return [part[:-1] if part.endswith("\r") else part for part in parts]


def fence_mask(lines: Sequence[str]) -> list[bool]:
    """True for each line inside a fenced code block, the fence lines included. A fence opens with three or more
    backticks or tildes, and closes with a line of the same character, at least as long, and nothing else."""
    mask: list[bool] = []
    opening = ""
    for line in lines:
        if opening:
            stripped = line.strip()
            mask.append(True)
            if stripped and set(stripped) == {opening[0]} and len(stripped) >= len(opening):
                opening = ""
            continue
        match = FENCE.match(line)
        mask.append(match is not None)
        if match is not None:
            opening = match.group(1)
    return mask


def line_limit(rel: str) -> int:
    """Rule A's limit for a document of the set: index.md, the five long documents, or the default."""
    if rel == INDEX_DOCUMENT:
        return INDEX_LINE_LIMIT
    if rel in LONG_DOCUMENTS:
        return LONG_LINE_LIMIT
    return DEFAULT_LINE_LIMIT


def rule_a(rel: str, text: str) -> list[Finding]:
    """Rule A: more physical lines than the limit. The finding sits on the first line over it."""
    limit = line_limit(rel)
    count = len(split_lines(text))
    if count <= limit:
        return []
    return [(rel, limit + 1, "A", f"{count} lines, the limit is {limit}")]


def rule_b(rel: str, text: str) -> list[Finding]:
    """Rule B: an internal id or the decision-log word, case-sensitive, on every line, fenced lines included."""
    return [
        (rel, number, "B", "internal id")
        for number, line in enumerate(split_lines(text), start=1)
        if ID_PATTERN.search(line) or LOG_WORD_PATTERN.search(line)
    ]


def map_targets(index_text: str) -> list[str]:
    """The project paths of the documents that the document map links to. Only links outside fences count."""
    lines = split_lines(index_text)
    in_map = False
    section: list[str] = []
    for line, fenced in zip(lines, fence_mask(lines), strict=True):
        if fenced:
            continue
        if line.startswith("## "):
            in_map = line.strip() == MAP_HEADING
        elif in_map:
            section.append(line)
    names: list[str] = []
    for _, target in link_targets(section):
        path = target.partition("#")[0]
        if path and not SCHEME.match(target):
            names.append(resolve_link(INDEX_DOCUMENT, path))
    return names


def rule_map(index_text: str) -> list[Finding]:
    """Rule A on index.md: the document map must hold a link. Without one the set is only the fixed documents, and
    the check could pass without reading any harness document."""
    if map_targets(index_text):
        return []
    return [(INDEX_DOCUMENT, 1, "A", "no document map links")]


def document_set(index_text: str) -> list[str]:
    """index.md, every document its document map links to, then AGENTS.md, CLAUDE.md and README.md, each once."""
    return list(dict.fromkeys([INDEX_DOCUMENT, *map_targets(index_text), *FIXED_DOCUMENTS]))


# --------------------------------------------------------------------------------------------------------------------
# Text helpers shared by rules C, D and E: backticked tokens, links and anchors.


def is_path_token(token: str) -> bool:
    """Rule C's selection: a slash, no space, colon or `<`, not at the start, and ends in / or a listed extension."""
    if "/" not in token or ":" in token or "<" in token or token.startswith("/"):
        return False
    if any(ch.isspace() for ch in token):
        return False
    return token.endswith("/") or token.endswith(EXTENSIONS)


def path_tokens(lines: Sequence[str]) -> list[tuple[int, str]]:
    """(line, token) of each backticked token that rule C selects, outside fenced blocks."""
    found: list[tuple[int, str]] = []
    for number, (line, fenced) in enumerate(zip(lines, fence_mask(lines), strict=True), start=1):
        if not fenced:
            found += [(number, token) for token in BACKTICK.findall(line) if is_path_token(token)]
    return found


def link_targets(lines: Sequence[str]) -> list[tuple[int, str]]:
    """(line, target) of each link outside fenced blocks: inline `](target)` links and reference definitions
    `[label]: target`. Inline code spans are not links, so they are removed first. A title after a target is dropped."""
    found: list[tuple[int, str]] = []
    for number, (line, fenced) in enumerate(zip(lines, fence_mask(lines), strict=True), start=1):
        if fenced:
            continue
        bare = CODE_SPAN.sub("", line)
        for raw in LINK_TARGET.findall(bare):
            words = raw.split()
            if words:
                found.append((number, words[0].strip("<>")))
        definition = REFERENCE_DEFINITION.match(bare)
        if definition is not None:
            found.append((number, definition.group(1).strip("<>")))
    return found


def resolve_link(doc: str, path: str) -> str:
    """The project-relative path a link names: from the folder of its document, or from the root after a slash."""
    if path.startswith("/"):
        return posixpath.normpath(path.lstrip("/"))
    return posixpath.normpath(posixpath.join(posixpath.dirname(doc), path))


def requested_paths(rel: str, text: str) -> set[str]:
    """The project paths that rules C and D judge in one document: each selected token, and each link's path. The
    caller looks these up and passes what it finds to the rules as facts."""
    lines = split_lines(text)
    paths = {token for _, token in path_tokens(lines)}
    for _, target in link_targets(lines):
        path = target.partition("#")[0]
        if path and not SCHEME.match(target):
            paths.add(resolve_link(rel, path))
    return paths


def linked_paths(rel: str, lines: Sequence[str]) -> set[str]:
    """The project-relative files that the links outside fenced blocks of a document name."""
    targets: set[str] = set()
    for _, target in link_targets(lines):
        path = target.partition("#")[0]
        if path and not SCHEME.match(target):
            targets.add(resolve_link(rel, path))
    return targets


def heading_title(line: str) -> str | None:
    """The text of an ATX heading line, without closing hashes, or None when the line is not a heading."""
    match = HEADING.match(line)
    if match is None:
        return None
    return CLOSING_HASHES.sub("", match.group(1).strip())


def heading_slug(title: str) -> str:
    """Rule D's slug: lower case; every character except letters, digits, spaces, hyphens and underscores removed;
    spaces become hyphens."""
    kept = "".join(ch for ch in title.strip().lower() if ch.isalnum() or ch in " -_")
    return kept.replace(" ", "-")


def heading_anchors(text: str) -> set[str]:
    """The anchors of a document's headings. A repeated slug gets -1, -2 and so on. Fenced lines are no headings."""
    lines = split_lines(text)
    counts: dict[str, int] = {}
    anchors: set[str] = set()
    for line, fenced in zip(lines, fence_mask(lines), strict=True):
        title = None if fenced else heading_title(line)
        if title is None:
            continue
        slug = heading_slug(title)
        seen = counts.get(slug, 0)
        anchors.add(slug if seen == 0 else f"{slug}-{seen}")
        counts[slug] = seen + 1
    return anchors


# --------------------------------------------------------------------------------------------------------------------
# Rules C, D and E: pure functions on text and the facts and anchors that the caller collected.


def path_problem(token: str, found: Found) -> str | None:
    """Rule C's judgement of one selected token, given what the project holds under it. A token ending in / names a
    folder, any other token a file; a token with * is a glob and needs a match."""
    exact, folded = found
    want = "dir" if token.endswith("/") else "file"
    noun = "folder" if want == "dir" else "file"
    if any(kind == want for _, kind in exact):
        return None
    if "*" in token:
        return f"glob matches no {noun}"
    if any(kind == want for _, kind in folded):
        return "name differs in case from the file name"
    return f"no such {noun}"


def rule_c(rel: str, text: str, facts: Facts) -> list[Finding]:
    """Rule C: each selected backticked path outside a fenced block exists, from the project root."""
    found: list[Finding] = []
    for number, token in path_tokens(split_lines(text)):
        problem = path_problem(token, facts[token])
        if problem is not None:
            found.append((rel, number, "C", problem))
    return found


def rule_d(rel: str, text: str, facts: Facts, anchors: Anchors) -> list[Finding]:
    """Rule D: a link to a repository file resolves with the exact case, and its #anchor is a heading of that file.
    A link with a scheme (http:, https:, mailto: and so on) is never looked up."""
    own = heading_anchors(text)
    found: list[Finding] = []
    for number, target in link_targets(split_lines(text)):
        if SCHEME.match(target):
            continue
        path, _, anchor = target.partition("#")
        where = rel
        if path:
            where = resolve_link(rel, path)
            exact, folded = facts[where]
            if not exact:
                if folded:
                    reason = "link differs in case from the file name"
                else:
                    reason = "link target not found"
                found.append((rel, number, "D", reason))
                continue
        if anchor:
            known = own if where == rel else anchors.get(where, frozenset())
            if anchor not in known:
                found.append((rel, number, "D", "no heading with this anchor"))
    return found


def rule_e(agents: str | None, claude: str | None, facts: Facts) -> list[Finding]:
    """Rule E: AGENTS.md has at most 15 lines and links the setup page once that page exists; CLAUDE.md has the line
    @AGENTS.md. A link inside a fenced block is not a link. A missing document is judged by rule A, so it is skipped."""
    found: list[Finding] = []
    if agents is not None:
        lines = split_lines(agents)
        if len(lines) > AGENTS_LINE_LIMIT:
            reason = f"{len(lines)} lines, the limit is {AGENTS_LINE_LIMIT}"
            found.append((AGENTS, AGENTS_LINE_LIMIT + 1, "E", reason))
        setup_exists = (ASSISTANT_SETUP, "file") in facts[ASSISTANT_SETUP][0]
        if setup_exists and ASSISTANT_SETUP not in linked_paths(AGENTS, lines):
            found.append((AGENTS, 1, "E", f"does not link {ASSISTANT_SETUP}"))
    if claude is not None and not any(line.strip() == "@AGENTS.md" for line in split_lines(claude)):
        found.append((CLAUDE, 1, "E", "has no line @AGENTS.md"))
    return found


# --------------------------------------------------------------------------------------------------------------------
# Rules F, G and H: pure functions on text. check_text_files, in the reading part below, reads each file through Tree.


def form_ids(text: str) -> list[tuple[int, str]]:
    """(line, value) of each line whose stripped text starts with `id:`, in file order. A value has its spaces and
    quotes removed."""
    found: list[tuple[int, str]] = []
    for number, line in enumerate(split_lines(text), start=1):
        stripped = line.strip()
        if stripped.startswith("id:"):
            found.append((number, "".join(ch for ch in stripped.removeprefix("id:") if ch not in " '\"")))
    return found


def rule_f(rel: str, text: str) -> list[Finding]:
    """Rule F: the spec form's id values are the spec fields, in order. An empty form, or one with no id line, is a
    finding on line 1. Otherwise the finding sits on the first value out of place, or on line 1 when a value is missing
    at the end."""
    found = form_ids(text)
    values = [value for _, value in found]
    if values == list(SPEC_FORM_IDS):
        return []
    if not values:
        return [(rel, 1, "F", "no id: line")]
    position = next(
        index for index, (got, want) in enumerate(itertools.zip_longest(values, SPEC_FORM_IDS)) if got != want
    )
    count = len(SPEC_FORM_IDS)
    if position >= len(values):
        return [(rel, 1, "F", f"missing {SPEC_FORM_IDS[position]} at position {position + 1}")]
    line = found[position][0]
    if position >= count:
        return [(rel, line, "F", f"extra {values[position]} at position {position + 1}, expected {count} values")]
    return [(rel, line, "F", f"position {position + 1} is {values[position]}, expected {SPEC_FORM_IDS[position]}")]


def rule_g(rel: str, text: str) -> list[Finding]:
    """Rule G: each line of PR_TEMPLATE_LINES is one line of the template, after the spaces at both ends of the
    template's line are removed. Each missing line is a finding on line 1, so an empty template gives one per line."""
    present = {line.strip(" ") for line in split_lines(text)}
    return [(rel, 1, "G", f'missing the line "{line}"') for line in PR_TEMPLATE_LINES if line not in present]


def logical_requirements(lines: Sequence[str]) -> list[tuple[int, str]]:
    """(first physical line, text) of each requirement after the joins. A line that ends in a backslash, after its
    trailing spaces are removed, joins the next line: the backslash and the next line's leading spaces are removed. A
    line whose stripped text starts with # never joins, even when it ends in a backslash; as pip reads the file, a
    comment line that follows a joined line ends that line. A backslash on the last line joins nothing."""
    joined: list[tuple[int, str]] = []
    parts: list[str] = []
    start = 1
    for number, line in enumerate(lines, start=1):
        if not parts:
            start = number
        body = line.rstrip(" ")
        continued = body.endswith("\\") and not line.strip().startswith("#")
        parts.append((body[:-1] if continued else body).lstrip(" "))
        if not continued:
            joined.append((start, "".join(parts).strip()))
            parts = []
    if parts:
        joined.append((start, "".join(parts).strip()))
    return joined


def rule_h(rel: str, text: str) -> list[Finding]:
    """Rule H: each requirement of a hashed requirement file has == and a --hash=sha256: option. As pip reads the file, a
    trailing comment (a # at the start or after spaces, to the end) is removed first. A joined line that is then blank,
    or starts with # or -, is skipped, so a -r or -c line names no file that is read."""
    found: list[Finding] = []
    for number, joined in logical_requirements(split_lines(text)):
        requirement = REQUIREMENT_COMMENT.sub("", joined).strip()
        if not requirement or requirement.startswith(("#", "-")):
            continue
        missing = [part for part in ("==", HASH_OPTION) if part not in requirement]
        if missing:
            found.append((rel, number, "H", f"{requirement.split()[0]}: no {' and no '.join(missing)}"))
    return found


# --------------------------------------------------------------------------------------------------------------------
# Reading the project. Tree is the one class that reads the disk; the functions here look names up with a listing.


def name_matches(name: str, part: str, fold: bool) -> bool:
    """One path part against one name: exact, or with case ignored when `fold`; a part with * is a glob."""
    if "*" in part:
        if fold:
            return fnmatch.fnmatchcase(name.casefold(), part.casefold())
        return fnmatch.fnmatchcase(name, part)
    if fold:
        return name.casefold() == part.casefold()
    return name == part


def resolve_pattern(pattern: str, listing: Listing) -> Found:
    """What the project holds under `pattern`, one part at a time, with the names taken from `listing`. A part with *
    is a glob. A `..` part names nothing. The result holds the exact matches, and the matches that differ only in case."""
    parts = [part for part in pattern.split("/") if part not in ("", ".")]
    if ".." in parts:
        return ((), ())
    exact = _walk(parts, listing, fold=False)
    folded = [path for path in _walk(parts, listing, fold=True) if path not in exact]
    return (tuple(_entry(path, listing) for path in exact), tuple(_entry(path, listing) for path in folded))


def _walk(parts: Sequence[str], listing: Listing, fold: bool) -> list[str]:
    prefixes = [""]
    for part in parts:
        grown: list[str] = []
        for prefix in prefixes:
            for name in listing(prefix) or []:
                if name_matches(name, part, fold):
                    grown.append(f"{prefix}/{name}" if prefix else name)
        prefixes = grown
    return prefixes


def _entry(path: str, listing: Listing) -> Entry:
    return (path, "dir" if listing(path) is not None else "file")


class Tree:
    """The one class that reads the project folder. It keeps each folder's names and each file's anchors between calls,
    so a folder is listed and a file is read once. Names are compared exactly; a name that differs only in case is
    reported apart, so the result is the same on Windows and Linux."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._names: dict[str, list[str] | None] = {}
        self._anchors: dict[str, frozenset[str]] = {}

    def listing(self, prefix: str) -> list[str] | None:
        """The names in a project folder, exact case, or None when the path is no folder."""
        if prefix not in self._names:
            try:
                self._names[prefix] = os.listdir(self._root / prefix)
            except OSError:
                self._names[prefix] = None
        return self._names[prefix]

    def find(self, pattern: str) -> Found:
        return resolve_pattern(pattern, self.listing)

    def read(self, rel: str) -> str | None:
        """The text of the file named exactly `rel`, with a leading UTF-8 byte-order mark removed; None when there is
        no such file. Raises UnicodeDecodeError when the file is not UTF-8."""
        exact, _ = self.find(rel)
        if (rel, "file") not in exact:
            return None
        return (self._root / rel).read_bytes().decode("utf-8-sig")

    def anchors(self, rel: str) -> frozenset[str]:
        """The heading anchors of a file; empty when it is missing, or is not UTF-8 text."""
        if rel not in self._anchors:
            try:
                text = self.read(rel)
            except UnicodeDecodeError:
                text = None
            self._anchors[rel] = frozenset(heading_anchors(text)) if text else frozenset()
        return self._anchors[rel]


def read_document(tree: Tree, rel: str) -> tuple[str | None, list[Finding]]:
    """The text of one document, or None with its finding: rule A for a required document that is missing, and for a
    document that is not UTF-8. A missing document that is not required is left to rule D, at the link naming it."""
    try:
        text = tree.read(rel)
    except UnicodeDecodeError:
        return None, [(rel, 1, "A", "not UTF-8")]
    if text is None and rel in REQUIRED_DOCUMENTS:
        return None, [(rel, 1, "A", "file not found")]
    return text, []


def read_rule_file(tree: Tree, rel: str, rule: str) -> tuple[str | None, list[Finding]]:
    """The text of a file that rule F, G or H reads: None when the file is absent, so the rule passes. A file that is not
    UTF-8 is a finding of that rule on line 1, as rule A reports a document."""
    try:
        return tree.read(rel), []
    except UnicodeDecodeError:
        return None, [(rel, 1, rule, "not UTF-8")]


def check_text_files(tree: Tree) -> list[Finding]:
    """Rules F, G and H: the spec form, the pull request template and each hashed requirement file, read through tree."""
    checks: list[tuple[str, str, Callable[[str, str], list[Finding]]]] = [
        (SPEC_FORM, "F", rule_f),
        (PR_TEMPLATE, "G", rule_g),
        *((name, "H", rule_h) for name in HASHED_REQUIREMENT_FILES),
    ]
    found: list[Finding] = []
    for rel, rule, judge in checks:
        text, problems = read_rule_file(tree, rel, rule)
        found += problems
        if text is not None:
            found += judge(rel, text)
    return found


def check_root(root: Path) -> list[Finding]:
    """Every rule over the project folder `root`, sorted by file, line and rule letter. Reads the documents, looks up
    each path they name, then gives the rules plain values. It also runs rules F to H through check_text_files, which
    reads the spec form, the pull request template and the hashed requirement files."""
    tree = Tree(root)
    index_text, found = read_document(tree, INDEX_DOCUMENT)
    texts: dict[str, str] = {}
    if index_text is not None:
        texts[INDEX_DOCUMENT] = index_text
    attempted = {INDEX_DOCUMENT}
    for rel in document_set(index_text or ""):
        if rel in attempted:
            continue
        attempted.add(rel)
        text, problems = read_document(tree, rel)
        found += problems
        if text is not None:
            texts[rel] = text
    if index_text is not None:
        found += rule_map(index_text)
    wanted = {ASSISTANT_SETUP}
    for rel, text in texts.items():
        wanted |= requested_paths(rel, text)
    facts = {path: tree.find(path) for path in wanted}
    anchors = {path: tree.anchors(path) for path, entry in facts.items() if (path, "file") in entry[0]}
    for rel, text in texts.items():
        found += rule_a(rel, text) + rule_b(rel, text) + rule_c(rel, text, facts)
        found += rule_d(rel, text, facts, anchors)
    found += rule_e(texts.get(AGENTS), texts.get(CLAUDE), facts)
    found += check_text_files(tree)
    return sorted(found, key=lambda item: (item[0], item[1], item[2]))


def finding_text(found: Finding) -> str:
    file, line, rule, reason = found
    return f"{file}:{line}: {rule} {reason}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="harness_check.py",
        description="Check the harness documents: line limits, internal ids, backticked paths, links and the assistant "
        "files. Exit 0 when nothing is found, 1 when something is.",
    )
    parser.add_argument(
        "--root", type=Path, default=REPO_ROOT, metavar="FOLDER", help="project root to check (default: the repository)"
    )
    args = parser.parse_args(argv)
    found = check_root(args.root)
    for item in found:
        print(finding_text(item))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
