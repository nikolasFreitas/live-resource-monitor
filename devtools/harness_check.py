"""Harness check: the rules of the harness documents that a script can read.

Standard library only. It reads files under the project root and opens no socket. The base comparison of rule K is the
one place that starts a process: git, with an argument list, no shell and a timeout, and only when GITHUB_BASE_REF is
set. Run from the project root as `python devtools/harness_check.py`; `--root FOLDER` checks another folder (the tests
do). Rules: A line limits and the document map, B internal ids, C backticked paths, D links and anchors, E AGENTS.md and
CLAUDE.md, F the spec form, G the pull request template, H the hashed requirement files, I the requirement table, J the
decision records, K the base comparison of the requirement table (pull requests only). A finding prints
`<file>:<line>: <rule> <reason>` on stdout; exit 0 when there is none, 1 otherwise. Notes (skips and their reasons) go to
stderr, each line starting `note: `. The rules are in devtools.md.

The rules are pure: each takes text, and facts or anchors that the caller collected. check_root reads the documents
and looks up each path they name; check_text_files reads the spec form, the pull request template and the hashed
requirement files; check_requirements reads the requirement table, the decision records and, for rule K, the base
copies through git. Tree is the one class that reads the disk.
"""

import argparse
import ast
import datetime
import fnmatch
import itertools
import os
import posixpath
import re
import subprocess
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
    ARCHITECTURE + name
    for name in ("limits.md", "protocol.md", "modules.md", "data-sources.md", "testing.md", "devtools.md")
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
FENCE = re.compile(r"^ {0,3}(`{3,}(?=[^`]*$)|~{3,})")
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
OBJECTIVES = ARCHITECTURE + "objectives.md"
CONSTRAINTS = ARCHITECTURE + "constraints.md"
TESTING = ARCHITECTURE + "testing.md"
REQUIREMENTS = ARCHITECTURE + "requirements.md"
REQUIREMENT_HISTORY = ARCHITECTURE + "requirements-history.md"
DECISION_FILES = (ARCHITECTURE + "decisions.md", ARCHITECTURE + "decisions-2.md")
REQUIREMENT_COLUMNS = ("Id", "Statement or pointer", "Status", "Source", "Verified by")
REQUIREMENT_HEADER = "| " + " | ".join(REQUIREMENT_COLUMNS) + " |"
REQUIREMENT_STATUSES = ("proposed", "decided", "built", "superseded", "retired")
ROW_ID = re.compile(r"(?:C|G|NG)[1-9][0-9]*|RQ-(?:DATA|LIM|LAG|DASH|PROTO|DEMO|MCP|OPS)-[0-9]{2}")
TEST_FOLDERS = ("tests", "devtools", "e2e", "lrm_mcp/tests")
TEST_PREFIXES = tuple(folder + "/" for folder in TEST_FOLDERS)
PLANNED = "planned:"
POINTER = "Pointer:"
BY_HAND = re.compile(r"by hand \(testing\.md, (.+)\)")
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?")
DIGIT = re.compile(r"[0-9]")
SOURCE_DOCUMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.md\b")
DECISION_REF = re.compile(r"(?<![A-Za-z0-9_-])D([0-9]+)(?![A-Za-z0-9_-])")
CELL_BOUNDARY = re.compile(r"(?<!\\)\|")
PROSE_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)")
ID_SHAPE = re.compile(r"(?:C|G|NG)[0-9]+|RQ-[A-Za-z]+-[0-9]+", re.IGNORECASE)
# An id named anywhere in a line. No letter or digit before it.
# After the digits of a C, G or NG id: no letter, no digit, and no dot followed by a digit.
# After the digits of an RQ id: no digit.
NAMED_ID = re.compile(
    r"(?<![A-Za-z0-9])(?:NG|C|G)[0-9]+(?![A-Za-z0-9]|\.[0-9])|(?<![A-Za-z0-9])RQ-[A-Za-z]+-[0-9]+(?![0-9])",
    re.IGNORECASE,
)
NAMED_ID_ROW = "a row that names an id must be a requirement row: its first cell is one bare id, and it has five cells"
SUPERSEDED_BY = re.compile(r"superseded by (.+)")
SUPERSEDED_DECISION = re.compile(r"Status: superseded by D([1-9][0-9]*)")
DATE_SHAPE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
CONSTRAINT_HEADING = re.compile(r"C([1-9][0-9]*)\. (.+)")
DECISION_HEADING = re.compile(r"D([1-9][0-9]*)\. .+")
DECISION_PREFIX = re.compile(r"D([0-9]+)")
BASE_REF = re.compile(r"[A-Za-z0-9._/-]+")
GIT_TIMEOUT = 30
NOTE_BASE_SKIPPED = "note: base comparison skipped: GITHUB_BASE_REF is not set, so this is not a pull request run"
REPO_ROOT = Path(__file__).resolve().parent.parent

# What the rules receive. Plain values only.
Finding = tuple[str, int, str, str]  # (file, line, rule letter, reason); file names use `/`
Entry = tuple[str, str]  # (project path in the exact case on disk, "file" or "dir")
Found = tuple[tuple[Entry, ...], tuple[Entry, ...]]  # (exact matches, matches that differ only in case)
Facts = Mapping[str, Found]  # what the project holds under each path that the documents name
Anchors = Mapping[str, frozenset[str]]  # the heading anchors of each file that a link names
Listing = Callable[[str], list[str] | None]  # the names in a project folder, or None when it is no folder
GitResult = tuple[int, str]  # (exit code, standard output text)
GitRunner = Callable[[Sequence[str], Path], GitResult]  # runs git with an argument list in a folder
Table = tuple[int, tuple[str, ...], list[tuple[int, list[str]]]]  # (header line, header cells, rows as (line, cells))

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
    backticks or tildes, and closes with a line of the same character, at least as long, and nothing else. A backtick
    opener whose info string holds a backtick is not a fence (CommonMark)."""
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


def heading_line(line: str) -> bool:
    """True for an ATX heading indented zero to three spaces; four or more spaces make a row, not a heading."""
    indent = len(line) - len(line.lstrip(" "))
    return indent <= 3 and heading_title(line.strip()) is not None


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
# Rules I, J and K: pure functions on text, and on the facts that check_requirements collects. A table starts at its
# header line and separator line; its rows are the `|` lines after it, up to the next table.


def table_cells(line: str) -> list[str]:
    """The cells of a `|` line: the bars at its ends go, and so do the spaces around each cell. A bar preceded by a
    backslash is escaped, as GitHub reads it: it stays in the text of its cell and does not end the cell."""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [cell.strip() for cell in CELL_BOUNDARY.split(body)]


def is_separator(line: str) -> bool:
    """A table's separator line: bars, dashes, colons and spaces, with at least one dash."""
    body = line.strip()
    return body.startswith("|") and "-" in body and set(body) <= set("|:- ")


def markdown_tables(text: str) -> list[Table]:
    """The tables of a text, outside fenced blocks. A table starts at a `|` line whose next line is a separator line.
    The `|` lines after it are its rows, up to the next table or the first blank line, as GitHub reads a table; other
    lines are skipped, so a heading may sit between."""
    lines = split_lines(text)
    mask = fence_mask(lines)
    tables: list[Table] = []
    rows: list[tuple[int, list[str]]] | None = None
    separator = -1
    for index, line in enumerate(lines):
        if mask[index] or index == separator:
            continue
        if not line.strip():
            rows = None
            continue
        if not line.strip().startswith("|"):
            continue
        if index + 1 < len(lines) and not mask[index + 1] and is_separator(lines[index + 1]):
            rows = []
            tables.append((index + 1, tuple(table_cells(line)), rows))
            separator = index + 1
        elif rows is not None:
            rows.append((index + 1, table_cells(line)))
    return tables


def is_requirement_table(header: tuple[str, ...]) -> bool:
    """A table whose first header cell is Id or Identifier (in any case) is a requirement table, unless it has exactly
    two header cells: an explanatory table. So is a five-cell table whose cells 2 to 5 equal the required header's cells
    2 to 5 (in any case). Any other table is not read."""
    if header[0].casefold() in ("id", "identifier") and len(header) != 2:
        return True
    return [cell.casefold() for cell in header[1:]] == [cell.casefold() for cell in REQUIREMENT_COLUMNS[1:]]


def rows_outside_tables(text: str, tables: list[Table]) -> list[int]:
    """The lines that start with `|` but are not the header, the separator or a row of any table of the text, outside
    fenced blocks. Such a line sits after a blank line that ended its table, or has no table at all."""
    lines = split_lines(text)
    mask = fence_mask(lines)
    covered: set[int] = set()
    for line, _, body in tables:
        covered.add(line)
        covered.add(line + 1)
        covered.update(number for number, _ in body)
    return [
        number
        for number, (raw, fenced) in enumerate(zip(lines, mask, strict=True), start=1)
        if not fenced and raw.strip().startswith("|") and number not in covered
    ]


def bare_id(cell: str) -> str:
    """A first cell without the `*`, `_`, backtick and space characters at its ends."""
    return cell.strip("*_` ")


def is_id_cell(cell: str) -> bool:
    """True when the bare cell has the shape of a row id, in any case: C, G or NG and digits, or RQ-<letters>-<digits>."""
    return ID_SHAPE.fullmatch(bare_id(cell)) is not None


def names_an_id(line: str) -> bool:
    """True when the line holds an id anywhere: C, G or NG and digits, or RQ-<letters>-<digits>, in any case."""
    return NAMED_ID.search(line) is not None


def bar_outside_code(line: str) -> bool:
    """True when the line holds an unescaped bar outside its inline code spans."""
    return CELL_BOUNDARY.search(PROSE_CODE_SPAN.sub("", line)) is not None


def line_after_table(lines: Sequence[str], tables: list[Table]) -> list[int]:
    """For each table, the first non-blank line after its separator that does not start with a bar, or that heads
    another table, when no blank line comes before it. It is a finding. GitHub reads a bar-less line or another table's
    header as a row. GitHub ends the table at a heading, which is also a finding."""
    starts = {line for line, _, _ in tables}
    found: list[int] = []
    for line, _, _ in tables:
        number = line + 2
        while number <= len(lines) and lines[number - 1].strip():
            if not lines[number - 1].strip().startswith("|") or number in starts:
                found.append(number)
                break
            number += 1
    return found


def requirement_rows(text: str) -> tuple[list[tuple[int, list[str]]], list[tuple[int, str]]]:
    """The rows, as (line, cells), then the table problems as (line, reason). The rows are those of every requirement
    table, and those of any other barred table whose first cell is an id (is_id_cell). A requirement table is one
    that is_requirement_table accepts. A header that differs from the required one is a problem, and its rows are
    still read. The first cell of a row is read bare; a decorated id is a problem. A barred-table line that names
    an id anywhere (names_an_id) and is not a row above is a problem, and so is the header of a table that is not
    a requirement table (NAMED_ID_ROW). Also a problem: a required header that starts no table; a line that holds
    an unescaped bar outside its code spans and does not start with one, so prose writes a bar in backticks; a
    line after a table's rows that does not start with one or heads another table, unless a blank line comes
    first; and a line that starts with `|` outside every table, after a blank line that ended one."""
    lines = split_lines(text)
    mask = fence_mask(lines)
    tables = markdown_tables(text)
    rows: list[tuple[int, list[str]]] = []
    problems: list[tuple[int, str]] = []
    for line, header, body in tables:
        requirement = is_requirement_table(header)
        if requirement and header != REQUIREMENT_COLUMNS:
            problems.append((line, "table header differs from the required header"))
        if not requirement and names_an_id(lines[line - 1]):
            problems.append((line, NAMED_ID_ROW))
        for row_line, cells in body:
            if requirement or is_id_cell(cells[0]):
                if is_id_cell(cells[0]) and bare_id(cells[0]) != cells[0]:
                    problems.append((row_line, "an id is written bare"))
                rows.append((row_line, [bare_id(cells[0]), *cells[1:]]))
            elif names_an_id(lines[row_line - 1]):
                problems.append((row_line, NAMED_ID_ROW))
    for number, (raw, fenced) in enumerate(zip(lines, mask, strict=True), start=1):
        if not fenced and not raw.strip().startswith("|") and bar_outside_code(raw):
            problems.append(
                (number, "a line with a | must be a table line starting with |; write a bar in prose as `|`")
            )
    for number in line_after_table(lines, tables):
        if heading_line(lines[number - 1]):
            problems.append((number, "a blank line must follow a table"))
        else:
            problems.append((number, "a blank line must follow a table: GitHub reads this line as a row"))
    outside = rows_outside_tables(text, tables)
    problems += [(number, "a table row outside a table: a blank line ends a table") for number in outside]
    starts = {line for line, _, _ in tables}
    for number, (raw, fenced) in enumerate(zip(lines, mask, strict=True), start=1):
        if not fenced and raw.strip() == REQUIREMENT_HEADER and number not in starts:
            problems.append((number, "the required header is not followed by a separator line"))
    return rows, problems


def row_kind(row_id: str) -> str:
    """C, G, NG or RQ for a valid row id; empty for any other text."""
    if ROW_ID.fullmatch(row_id) is None:
        return ""
    if row_id.startswith("RQ-"):
        return "RQ"
    return "NG" if row_id.startswith("NG") else row_id[0]


def home_checked(status: str) -> bool:
    """False for a retired row and a row superseded by an id: their home text may be gone, so rule I skips them."""
    return status != "retired" and not status.startswith("superseded by ")


def status_reasons(status: str, ids: frozenset[str]) -> list[str]:
    """Rule I's check of the Status cell: one of the list, or superseded by an id that names a row."""
    if not status:
        return ["Status is empty"]
    if status in REQUIREMENT_STATUSES:
        return []
    superseded = SUPERSEDED_BY.fullmatch(status)
    if superseded is not None:
        return [] if superseded.group(1) in ids else [f"superseded by {superseded.group(1)} names no row"]
    return [f"Status {status!r} is not proposed, decided, built, superseded, retired or superseded by <id>"]


def statement_reasons(row_id: str, statement: str, status: str, homes: Mapping[str, str]) -> list[str]:
    """Rule I's check of the statement or pointer cell. A cell that does not start with Pointer: holds no digit. A C, G
    or NG cell is its home title, and a C home title that holds a digit needs the Pointer: form."""
    if not statement:
        return ["statement is empty"]
    if statement.startswith(POINTER) or not home_checked(status):
        return []
    reasons: list[str] = []
    if DIGIT.search(statement):
        reasons.append("statement holds a digit")
    kind = row_kind(row_id)
    if kind in ("C", "G", "NG"):
        home = homes.get(row_id)
        if home is None:
            reasons.append("no home title for it in its document")
        elif statement != home:
            reasons.append("statement is neither the home title nor a Pointer: form")
        elif kind == "C" and DIGIT.search(home):
            reasons.append("the home title holds a digit, so the cell must start with Pointer:")
    return reasons


def source_reasons(source: str, map_names: frozenset[str], decision_ids: frozenset[str]) -> list[str]:
    """Rule I's check of the Source cell: each `<name>.md` is a document of the map, each D<n> names a decision heading
    with no leading zero (D0 is none), and the cell names at least one of them that resolves."""
    if not source:
        return ["Source is empty"]
    names = SOURCE_DOCUMENT.findall(source)
    numbers = DECISION_REF.findall(source)
    reasons = [f"Source names {name}, which is not in the document map" for name in names if name not in map_names]
    for number in numbers:
        if number == "0" or number != str(int(number)):
            reasons.append(f"Source names D{number}; a decision number has no leading zero, and D0 does not exist")
        if f"D{int(number)}" not in decision_ids:
            reasons.append(f"Source names D{int(number)}, which is no decision heading")
    resolves = any(name in map_names for name in names) or any(f"D{int(n)}" in decision_ids for n in numbers)
    if not resolves:
        reasons.append("Source names no document of the map and no decision")
    return reasons


def without_notes(entry: str) -> str | None:
    """The entry with every parenthesised note removed, nested notes included. None when the parentheses do not
    balance."""
    kept: list[str] = []
    depth = 0
    for char in entry:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0:
            kept.append(char)
    return "".join(kept) if depth == 0 else None


def split_entries(cell: str) -> list[str] | None:
    """The `;`-separated entries of a Verified by cell, split only outside parentheses. None when they do not
    balance."""
    entries: list[str] = []
    current: list[str] = []
    depth = 0
    for char in cell:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return None
        if char == ";" and depth == 0:
            entries.append("".join(current))
            current = []
        else:
            current.append(char)
    if depth != 0:
        return None
    entries.append("".join(current))
    return entries


def verified_entry(entry: str) -> tuple[str, str]:
    """(kind, value) of one Verified by entry: a to e; an empty kind for text that is none of them; "?" when its
    parentheses do not balance. Parentheses are notes, except in kind c, where they hold the heading."""
    by_hand = BY_HAND.fullmatch(entry)
    if by_hand is not None:
        return "c", by_hand.group(1).strip()
    stripped = without_notes(entry)
    if stripped is None:
        return "?", entry
    bare = stripped.strip()
    if bare == "review":
        return "d", bare
    if bare.startswith(PLANNED):
        return "b", bare[len(PLANNED) :].strip()
    if all(ROW_ID.fullmatch(part.strip()) for part in bare.split(",")):
        return "e", bare
    if IDENTIFIER.fullmatch(bare):
        return "a", bare
    return "", bare


def planned_reasons(value: str) -> list[str]:
    """Rule I's check of a planned path: no `..` part, not a folder, and under one of the four test folders once it is
    normalised with posixpath.normpath."""
    if not value:
        return ["planned: names no path"]
    if ".." in value.split("/"):
        return [f"planned path {value!r} leaves its folder with .."]
    normal = posixpath.normpath(value)
    if value.endswith("/") or normal in TEST_FOLDERS:
        return [f"planned path {value!r} is a folder, not a file"]
    if not normal.startswith(TEST_PREFIXES):
        return [f"planned path {value!r} is not in tests, devtools, e2e or lrm_mcp/tests"]
    return []


def verified_reasons(
    status: str, verified: str, ids: frozenset[str], headings: frozenset[str], test_names: frozenset[str]
) -> list[str]:
    """Rule I's check of the Verified by cell: each entry is a test, a planned path, a by-hand heading, review or
    ids."""
    if not verified:
        return ["Verified by is empty"]
    parts = split_entries(verified)
    if parts is None:
        return ["Verified by has parentheses that do not balance"]
    reasons: list[str] = []
    kinds: set[str] = set()
    for part in parts:
        entry = part.strip()
        kind, value = verified_entry(entry)
        kinds.add(kind)
        if kind == "?":
            reasons.append(f"Verified by entry {entry!r} has parentheses that do not balance")
        elif kind == "":
            reasons.append(f"Verified by entry `{entry}` is none of the five kinds")
        elif kind == "a" and value not in test_names:
            reasons.append(f"no test or method named {value} in the test folders")
        elif kind == "b":
            reasons += planned_reasons(value)
            if status == "built":
                reasons.append("planned: is not allowed on a built row")
        elif kind == "c" and value not in headings:
            reasons.append(f"no ## heading {value!r} in testing.md")
        elif kind == "e":
            reasons += [
                f"{item.strip()} is not the id of a row" for item in value.split(",") if item.strip() not in ids
            ]
    if "e" in kinds and not kinds & {"a", "c", "d"}:
        reasons.append("Verified by lists only ids, which count only with a test, a by-hand heading or review")
    if status == "built" and not kinds & {"a", "c", "d"}:
        reasons.append("a built row needs a test, a by-hand heading or review")
    return reasons


def rule_i(
    text: str,
    homes: Mapping[str, str],
    map_names: frozenset[str],
    decision_ids: frozenset[str],
    headings: frozenset[str],
    test_names: frozenset[str],
) -> list[Finding]:
    """Rule I: each row of a requirement table has five cells, a valid and unique id, a valid status, a statement or
    pointer that matches its home, a source and verified-by entries. A finding names the row id and sits on its line."""
    rows, problems = requirement_rows(text)
    found: list[Finding] = [(REQUIREMENTS, line, "I", reason) for line, reason in problems]
    checked: list[tuple[int, list[str]]] = []
    for line, cells in rows:
        if len(cells) == 5:
            checked.append((line, cells))
        else:
            label = cells[0] if cells and cells[0] else "(no id)"
            found.append((REQUIREMENTS, line, "I", f"{label}: row has {len(cells)} cells, expected 5"))
    ids = frozenset(cells[0] for _, cells in checked)
    seen: set[str] = set()
    for line, cells in checked:
        row_id, statement, status, source, verified = cells
        reasons: list[str] = []
        if row_id in seen:
            reasons.append("duplicate id")
        seen.add(row_id)
        if ROW_ID.fullmatch(row_id) is None:
            reasons.append("not an id of the form C<n>, G<n>, NG<n> or RQ-<AREA>-<nn>")
        reasons += status_reasons(status, ids)
        reasons += statement_reasons(row_id, statement, status, homes)
        reasons += source_reasons(source, map_names, decision_ids)
        reasons += verified_reasons(status, verified, ids, headings, test_names)
        label = row_id or "(no id)"
        found += [(REQUIREMENTS, line, "I", f"{label}: {reason}") for reason in reasons]
    return found


def level_two_headings(text: str) -> list[tuple[int, str]]:
    """(line, title) of each `## ` heading outside fenced blocks."""
    lines = split_lines(text)
    return [
        (number, heading_title(line) or "")
        for number, (line, fenced) in enumerate(zip(lines, fence_mask(lines), strict=True), start=1)
        if not fenced and line.startswith("## ")
    ]


def decision_headings(text: str) -> list[tuple[int, int]]:
    """(line, n) of each `## D<n>. <title>` heading, in file order."""
    found: list[tuple[int, int]] = []
    for line, heading in level_two_headings(text):
        match = DECISION_HEADING.fullmatch(heading)
        if match is not None:
            found.append((line, int(match.group(1))))
    return found


def status_findings(
    rel: str, lines: Sequence[str], start: int, end: int, label: str, known: frozenset[str]
) -> list[Finding]:
    """Rule J's Status check of one record: its lines start..end-1 (1-based). The Status line is its last non-blank line
    and reads as one of the three forms. A line that only looks like one (another case, or not at column 0) is a
    finding."""
    body = range(start, end)
    nonblank = [line for line in body if lines[line - 1].strip()]
    found: list[Finding] = []
    for line in body:
        text = lines[line - 1]
        if not text.startswith("Status:"):
            if text.strip().casefold().startswith("status:"):
                found.append((rel, line, "J", f"{label}: Status line must start the line as Status:"))
            continue
        if not nonblank or line != nonblank[-1]:
            found.append((rel, line, "J", f"{label}: the Status line is not the record's last line"))
        elif text not in ("Status: built", "Status: decided, not built"):
            superseded = SUPERSEDED_DECISION.fullmatch(text)
            if superseded is None or f"D{superseded.group(1)}" not in known:
                found.append((rel, line, "J", f"{label}: the Status line is not one of the three forms"))
    return found


def rule_j(sources: Sequence[tuple[str, str]]) -> list[Finding]:
    """Rule J: each `## D<n>. <title>` heading of the sources, in file order, counts up from D1 by one, with no repeat
    or gap. A `## ` heading that starts with D and a digit but is not in that form is a finding, and its record's
    Status line is still checked. Its number, when it has one, counts in the sequence, so the next good heading is not
    reported as out of order. A record runs from its heading to the next `## ` heading or the end of its file."""
    known = frozenset(f"D{number}" for _, text in sources for _, number in decision_headings(text))
    found: list[Finding] = []
    last = 0
    for rel, text in sources:
        lines = split_lines(text)
        headings = level_two_headings(text)
        boundaries = [line for line, _ in headings]
        for line, title in headings:
            end = next((boundary for boundary in boundaries if boundary > line), len(lines) + 1)
            match = DECISION_HEADING.fullmatch(title)
            if match is None:
                prefix = DECISION_PREFIX.match(title)
                if prefix is not None:
                    found.append((rel, line, "J", "not a decision heading of the form ## D<n>. <title>"))
                    last = max(last, int(prefix.group(1)))
                    found += status_findings(rel, lines, line, end, title, known)
                continue
            number = int(match.group(1))
            if number != last + 1:
                found.append((rel, line, "J", f"D{number} is not the next number: expected D{last + 1}"))
            last = max(last, number)
            found += status_findings(rel, lines, line, end, f"D{number}", known)
    return found


def constraint_titles(text: str) -> dict[str, str]:
    """C id -> title, from the `## C<n>. <title>` headings of constraints.md."""
    titles: dict[str, str] = {}
    for _, heading in level_two_headings(text):
        match = CONSTRAINT_HEADING.fullmatch(heading)
        if match is not None:
            titles[f"C{match.group(1)}"] = match.group(2)
    return titles


def goal_homes(text: str) -> dict[str, str]:
    """G id -> its Goal, from the table of objectives.md that has an Id and a Goal column."""
    homes: dict[str, str] = {}
    for _, header, rows in markdown_tables(text):
        if header[:1] == ("Id",) and "Goal" in header:
            column = header.index("Goal")
            homes.update({cells[0]: cells[column] for _, cells in rows if len(cells) > column})
    return homes


def non_goal_homes(text: str) -> dict[str, str]:
    """NG id -> its first column (the non-goal), from the table of objectives.md with an Id column. Without one, none."""
    homes: dict[str, str] = {}
    for _, header, rows in markdown_tables(text):
        if header[:1] == ("Not a goal",) and "Id" in header:
            column = header.index("Id")
            homes.update({cells[column]: cells[0] for _, cells in rows if len(cells) > column and cells[column]})
    return homes


def test_definitions(text: str) -> frozenset[str]:
    """Class names, and Class.method for each method defined directly in a class body. Raises SyntaxError."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.ClassDef):
            names.add(node.name)
            names.update(
                f"{node.name}.{item.name}"
                for item in node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            )
    return frozenset(names)


def row_map(rows: Sequence[tuple[int, list[str]]]) -> dict[str, tuple[int, str, str]]:
    """Id -> (line, statement, status) of each row. The first row of an id counts; a cell that a row lacks is empty."""
    found: dict[str, tuple[int, str, str]] = {}
    for line, cells in rows:
        if cells[0] not in found:
            found[cells[0]] = (line, cells[1] if len(cells) > 1 else "", cells[2] if len(cells) > 2 else "")
    return found


def is_dated_bullet(line: str) -> bool:
    """A top-level `- ` item whose text starts with an ISO date that exists, then the end of the line, a space, a comma
    or a full stop."""
    if not line.startswith("- "):
        return False
    text = line[2:]
    stamp, rest = text[:10], text[10:]
    if DATE_SHAPE.fullmatch(stamp) is None:
        return False
    try:
        datetime.date.fromisoformat(stamp)
    except ValueError:
        return False
    return rest == "" or rest[0] in " ,."


def dated_entries(text: str | None) -> dict[str, int]:
    """The dated bullets under each `## <id>` heading (see is_dated_bullet). Absent text has none."""
    counts: dict[str, int] = {}
    if text is None:
        return counts
    lines = split_lines(text)
    current: str | None = None
    for line, fenced in zip(lines, fence_mask(lines), strict=True):
        if fenced:
            continue
        if line.startswith("#"):
            words = line[3:].split() if line.startswith("## ") else []
            current = words[0] if words else None
        elif current is not None and is_dated_bullet(line):
            counts[current] = counts.get(current, 0) + 1
    return counts


def closes_row(status: str) -> bool:
    """A Status that rule K treats as a change of its own: superseded, superseded by an id, or retired."""
    return status in ("superseded", "retired") or status.startswith("superseded by ")


def rule_k(head: str, base: str | None, head_history: str | None, base_history: str | None) -> list[Finding]:
    """Rule K: no id of the base table may disappear; a missing id is a finding on line 1 of requirements.md that names
    it. A changed id (its statement or pointer cell differs, or its Status becomes one that closes a row and was not
    that exact Status in the base) needs more dated bullets under its heading in the head history than in the base
    history; that finding sits on the head row's line and names the id. A new id and a move between proposed, decided
    and built need none. With no base table every id is new."""
    if base is None:
        return []
    head_rows = row_map(requirement_rows(head)[0])
    base_rows = row_map(requirement_rows(base)[0])
    head_counts = dated_entries(head_history)
    base_counts = dated_entries(base_history)
    found: list[Finding] = []
    for row_id in base_rows:
        if row_id not in head_rows:
            found.append((REQUIREMENTS, 1, "K", f"{row_id} is missing: an id may not be removed"))
    for row_id, (line, statement, status) in head_rows.items():
        if row_id not in base_rows:
            continue
        _, base_statement, base_status = base_rows[row_id]
        changed = statement != base_statement or (closes_row(status) and status != base_status)
        if changed and head_counts.get(row_id, 0) <= base_counts.get(row_id, 0):
            found.append((REQUIREMENTS, line, "K", f"{row_id} changed without a new dated entry in requirement history"))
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

    @property
    def root(self) -> Path:
        return self._root

    def python_files(self, folders: Sequence[str]) -> list[str]:
        """Each .py file under the folders, recursively, as a project path with `/`, sorted. A folder that does not exist
        is skipped."""
        found: list[str] = []
        for folder in folders:
            base = self._root / folder
            if not base.is_dir():
                continue
            for directory, _, names in os.walk(base):
                for name in names:
                    if name.endswith(".py"):
                        found.append((Path(directory) / name).relative_to(self._root).as_posix())
        return sorted(found)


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


# --------------------------------------------------------------------------------------------------------------------
# Rules I, J and K: the reader. check_requirements reads the files through Tree; only rule K runs git, through run.


class GitFailure(Exception):
    """A git call that could not run, timed out or printed text that is not UTF-8. Its message is rule K's reason."""


def run_git(args: Sequence[str], root: Path) -> GitResult:
    """Runs git with the argument list in `root`: no shell, a timeout, no check. Returns (exit code, standard output)."""
    done = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=GIT_TIMEOUT, check=False
    )
    return done.returncode, done.stdout


def git(run: GitRunner, root: Path, args: Sequence[str]) -> GitResult:
    """One git call through `run`. A call that cannot start, times out or prints text that is not UTF-8 raises
    GitFailure."""
    try:
        return run(args, root)
    except subprocess.TimeoutExpired:
        raise GitFailure(f"git timed out after {GIT_TIMEOUT} s, so the base was not compared") from None
    except UnicodeDecodeError:
        raise GitFailure("git printed text that is not UTF-8, so the base was not compared") from None
    except (OSError, subprocess.SubprocessError):
        raise GitFailure("git could not run, so the base was not compared") from None


def base_has(run: GitRunner, root: Path, ref: str, rel: str) -> bool:
    """Whether origin/<ref> holds the file `rel`, asked with ls-tree. An empty listing means absent. A git call that
    fails is a GitFailure: it is never a sign that the file is absent."""
    code, listing = git(run, root, ["ls-tree", "--name-only", f"origin/{ref}", "--", rel])
    if code != 0:
        raise GitFailure(f"git could not list origin/{ref}, so the base was not compared")
    return rel in listing.splitlines()


def base_copy(run: GitRunner, root: Path, ref: str, rel: str) -> str | None:
    """The text of `rel` at origin/<ref>, or None when that commit has no such file."""
    if not base_has(run, root, ref, rel):
        return None
    code, text = git(run, root, ["show", f"origin/{ref}:{rel}"])
    if code != 0:
        raise GitFailure(f"could not read origin/{ref}:{rel}, so the base was not compared")
    return text.removeprefix("\ufeff")


def ref_problem(ref: str) -> str | None:
    """Why rule K does not accept a base ref, or None: letters, digits, dot, underscore, hyphen and slash; no `..`; not
    starting with a hyphen or a slash."""
    if BASE_REF.fullmatch(ref) is None or ".." in ref or ref.startswith(("-", "/")):
        return f"base ref {ref!r} is not accepted: use letters, digits, dot, underscore, hyphen and slash only"
    return None


def check_base(tree: Tree, head: str | None, ref: str, run: GitRunner, note: Callable[[str], None]) -> list[Finding]:
    """Rule K's reader: it checks the ref, asks git for origin/<ref>, reads the two base copies and compares them with
    the head through rule_k. An absent head (None) has no ids, so every base id is missing. A git failure is a finding
    of rule K on line 1, never a silent pass."""
    problem = ref_problem(ref)
    if problem is not None:
        return [(REQUIREMENTS, 1, "K", problem)]
    head_history, found = read_rule_file(tree, REQUIREMENT_HISTORY, "K")
    try:
        code, _ = git(run, tree.root, ["rev-parse", "--verify", "--quiet", f"origin/{ref}^{{commit}}"])
        if code != 0:
            reason = f"base origin/{ref} not found: the branch name may be wrong, or the checkout needs fetch-depth: 0"
            return found + [(REQUIREMENTS, 1, "K", reason)]
        base = base_copy(run, tree.root, ref, REQUIREMENTS)
        base_history = base_copy(run, tree.root, ref, REQUIREMENT_HISTORY)
    except GitFailure as failure:
        return found + [(REQUIREMENTS, 1, "K", str(failure))]
    if base is None:
        if head is None:
            note(f"note: requirement checks skipped: {REQUIREMENTS} is absent")
        else:
            note(f"note: base comparison: origin/{ref} has no requirements.md, every id is new")
    else:
        note(f"note: base comparison against origin/{ref}: {len(row_map(requirement_rows(base)[0]))} ids compared")
    return found + rule_k("" if head is None else head, base, head_history, base_history)


def read_text(tree: Tree, rel: str) -> str | None:
    """The text of a file, or None when it is absent or not UTF-8 (the rule that reads it reports that)."""
    try:
        return tree.read(rel)
    except UnicodeDecodeError:
        return None


def collect_test_names(tree: Tree, note: Callable[[str], None]) -> frozenset[str]:
    """The class and method names of the test folders. A file that is not UTF-8 or does not parse is skipped and named
    in a note."""
    names: set[str] = set()
    for rel in tree.python_files(TEST_FOLDERS):
        text = read_text(tree, rel)
        if text is None:
            note(f"note: {rel} is not UTF-8, so its names are not collected")
            continue
        try:
            names |= test_definitions(text)
        except (SyntaxError, ValueError):
            note(f"note: {rel} does not parse, so its names are not collected")
    return frozenset(names)


def requirement_facts(
    tree: Tree, index_text: str | None, note: Callable[[str], None]
) -> tuple[dict[str, str], frozenset[str], frozenset[str], frozenset[str]]:
    """What rule I looks names up in: the home titles of the C, G and NG ids, the file names of the document map, the
    `## ` headings of testing.md and the test names. Each is empty when its file is absent."""
    constraints = read_text(tree, CONSTRAINTS) or ""
    objectives = read_text(tree, OBJECTIVES) or ""
    testing = read_text(tree, TESTING) or ""
    homes = {**constraint_titles(constraints), **goal_homes(objectives), **non_goal_homes(objectives)}
    map_names = frozenset(posixpath.basename(path) for path in map_targets(index_text or ""))
    headings = frozenset(title for _, title in level_two_headings(testing))
    return homes, map_names, headings, collect_test_names(tree, note)


def read_decisions(tree: Tree, note: Callable[[str], None]) -> tuple[list[tuple[str, str]], list[Finding]]:
    """The texts of the decision files that exist, in order, and the problems of reading them. A missing decisions.md is
    a note; a missing decisions-2.md is none."""
    texts: list[tuple[str, str]] = []
    found: list[Finding] = []
    for rel in DECISION_FILES:
        text, problems = read_rule_file(tree, rel, "J")
        found += problems
        if text is not None:
            texts.append((rel, text))
        elif not problems and rel == DECISION_FILES[0]:
            note(f"note: decision records skipped: {rel} is absent")
    return texts, found


def check_requirements(
    tree: Tree, index_text: str | None, base_ref: str | None, run: GitRunner, notes: list[str] | None
) -> list[Finding]:
    """Rules I, J and K. Notes go to `notes` when it is a list. Rule K runs git through `run`, and only when `base_ref`
    is set. A pull request that deletes the requirement table still runs rule K: every base id is then missing."""

    def note(line: str) -> None:
        if notes is not None:
            notes.append(line)

    texts, found = read_decisions(tree, note)
    found += rule_j(texts)
    decision_ids = frozenset(f"D{number}" for _, text in texts for _, number in decision_headings(text))
    if not base_ref:
        note(NOTE_BASE_SKIPPED)
    head, problems = read_rule_file(tree, REQUIREMENTS, "I")
    found += problems
    if head is None:
        if problems:
            return found
        if base_ref:
            return found + check_base(tree, None, base_ref, run, note)
        note(f"note: requirement checks skipped: {REQUIREMENTS} is absent")
        return found
    homes, map_names, headings, test_names = requirement_facts(tree, index_text, note)
    found += rule_i(head, homes, map_names, decision_ids, headings, test_names)
    if base_ref:
        found += check_base(tree, head, base_ref, run, note)
    return found


def check_root(
    root: Path, base_ref: str | None = None, run: GitRunner = run_git, notes: list[str] | None = None
) -> list[Finding]:
    """Every rule over the project folder `root`, sorted by file, line and rule letter. Reads the documents, looks up
    each path they name, then gives the rules plain values. It also runs rules F to H through check_text_files, and
    rules I to K through check_requirements. `base_ref` is the pull request's base branch (GITHUB_BASE_REF) or None;
    `run` runs git for rule K; `notes`, when a list is given, receives the note lines."""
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
    found += check_requirements(tree, index_text, base_ref, run, notes)
    return sorted(found, key=lambda item: (item[0], item[1], item[2]))


def finding_text(found: Finding) -> str:
    file, line, rule, reason = found
    return f"{file}:{line}: {rule} {reason}"


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="harness_check.py",
        description="Check the harness documents: line limits, internal ids, backticked paths, links and the assistant "
        "files. Exit 0 when nothing is found, 1 when something is.",
    )
    parser.add_argument(
        "--root", type=Path, default=REPO_ROOT, metavar="FOLDER", help="project root to check (default: the repository)"
    )
    args = parser.parse_args(argv)
    env = os.environ if environ is None else environ
    notes: list[str] = []
    found = check_root(args.root, base_ref=env.get("GITHUB_BASE_REF"), notes=notes)
    for item in found:
        print(finding_text(item))
    for line in notes:
        print(line, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
