"""Tests for devtools/harness_check.py. Standard library only; run with unittest or pytest.

Most rule tests call a rule with plain values: the text, the facts about each path (from listing_of, a fake project
listing made of plain entries) and the heading anchors. The FixtureCase classes (SetTests, TreeTests, CommandLineTests,
EndToEndRuleTests, SpecFormTests, PullRequestTemplateTests, HashedRequirementTests, RequirementTableTests,
DecisionRecordTests, RequirementDiffTests, MissingFileTests) use small folder trees in a temporary folder, passed as
--root. ConstantsTests reads the line-limit bullet of index.md and StandardLibraryTests reads the script's own
source (imports). LandedRequirementTests reads the requirement files of the project through the checker's own
readers. No test runs the whole check on the project: CI's Harness check step does. No test uses the network: a
link test makes every network call fail. The base comparison of rule K runs through a fake git runner, so no test runs
git. Fixture text holds no ticket id and no decision-log word; the tests build those from the constants below.
"""

import ast
import contextlib
import io
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from unittest import mock

import harness_check as hc

DEVTOOLS = Path(__file__).resolve().parent
ROOT = DEVTOOLS.parent
SCRIPT = DEVTOOLS / "harness_check.py"
ARCH = "harness/architecture/"
INDEX = ARCH + "index.md"
OBJECTIVES = ARCH + "objectives.md"
NAMED_ID_ROW = "a row that names an id must be a requirement row: its first cell is one bare id, and it has five cells"
TESTING = ARCH + "testing.md"
SETUP = hc.ASSISTANT_SETUP
MAP_HEADING = hc.MAP_HEADING
ID_PREFIXES = ("R", "F", "H", "EG", "GC")
LOG_WORD = "DEC" + "ISIONS"
SKIP_TOKENS = (
    "/healthz",
    "/ws",
    "/vendor/",
    "text/javascript; charset=utf-8",
    "HTTP/1.1",
    "ws://",
    "http://127.0.0.1:<port>",
    "0.0.0.0/8",
    "// BEGIN layout pure",
    "ws://<page host>/ws",
)
BASE_FILES = {
    INDEX: "# Architecture index\n\n## Document map\n\n| Document | Answers |\n|---|---|\n"
    "| [objectives](objectives.md) | Purpose |\n| [testing](testing.md) | Checks |\n\n## Change map\n",
    OBJECTIVES: "# Objectives\n",
    TESTING: "# Testing\n",
    "AGENTS.md": "# Instructions\n",
    "CLAUDE.md": "@AGENTS.md\n",
    "README.md": "# Readme\n",
}
BASE_ENTRIES = [INDEX, OBJECTIVES, TESTING, "AGENTS.md", "CLAUDE.md", "README.md"]
Codes = list[tuple[str, int, str]]


def codes(findings: Sequence[hc.Finding]) -> Codes:
    """(file, line, rule) of each finding; the reason is checked separately where it matters."""
    return [(found[0], found[1], found[2]) for found in findings]


def listing_of(entries: Sequence[str]) -> Callable[[str], list[str] | None]:
    """A fake project listing from plain entries: a file is its path, a folder ends in a slash or holds an entry."""
    names: dict[str, set[str]] = {"": set()}
    for entry in entries:
        parts = [part for part in entry.split("/") if part]
        is_folder = entry.endswith("/")
        for depth in range(1, len(parts) + 1):
            names.setdefault("/".join(parts[: depth - 1]), set()).add(parts[depth - 1])
            if depth < len(parts) or is_folder:
                names.setdefault("/".join(parts[:depth]), set())

    def listing(prefix: str) -> list[str] | None:
        return sorted(names[prefix]) if prefix in names else None

    return listing


def facts(entries: Sequence[str], paths: Sequence[str] | set[str]) -> dict[str, hc.Found]:
    """What a fake project holds under each path, as the reader would collect it."""
    listing = listing_of(entries)
    return {path: hc.resolve_pattern(path, listing) for path in paths}


def scan_c(text: str, entries: Sequence[str] = ()) -> list[hc.Finding]:
    """Rule C on one document of a fake project made of the base entries and `entries`."""
    found = facts(BASE_ENTRIES + list(entries), hc.requested_paths(OBJECTIVES, text))
    return hc.rule_c(OBJECTIVES, text, found)


def scan_d(text: str, entries: Sequence[str] = (), anchors: Mapping[str, frozenset[str]] | None = None) -> list[hc.Finding]:
    """Rule D on one document of a fake project made of the base entries and `entries`."""
    found = facts(BASE_ENTRIES + list(entries), hc.requested_paths(OBJECTIVES, text))
    return hc.rule_d(OBJECTIVES, text, found, dict(anchors or {}))


class FixtureCase(unittest.TestCase):
    """A temporary project root. build() writes the base files with the changes applied; None removes a file. The base is
    BASE_FILES unless a class or a call names another."""

    base: Mapping[str, str] = BASE_FILES

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def build(self, changes: Mapping[str, str | None] | None = None, base: Mapping[str, str] | None = None) -> None:
        files = dict(self.base if base is None else base)
        for name, text in (changes or {}).items():
            if text is None:
                files.pop(name, None)
            else:
                files[name] = text
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf-8"))

    def run_check(
        self,
        changes: Mapping[str, str | None] | None = None,
        base: Mapping[str, str] | None = None,
        base_ref: str | None = None,
        run: hc.GitRunner = hc.run_git,
    ) -> list[hc.Finding]:
        self.build(changes, base)
        return hc.check_root(self.root, base_ref=base_ref, run=run)

    def check(self, changes: Mapping[str, str | None] | None = None, base: Mapping[str, str] | None = None) -> Codes:
        return codes(self.run_check(changes, base))


class LineLimitTests(unittest.TestCase):
    """Rule A: physical lines against the limit of each document (plain text)."""

    def test_a_default_document_keeps_160_lines_and_fails_at_161(self) -> None:
        self.assertEqual(hc.rule_a(OBJECTIVES, "x\n" * 160), [])
        self.assertEqual(codes(hc.rule_a(OBJECTIVES, "x\n" * 161)), [(OBJECTIVES, 161, "A")])

    def test_index_md_keeps_110_lines_and_fails_at_111(self) -> None:
        self.assertEqual(hc.rule_a(INDEX, "x\n" * 110), [])
        self.assertEqual(codes(hc.rule_a(INDEX, "x\n" * 111)), [(INDEX, 111, "A")])

    def test_the_five_long_documents_keep_220_lines_and_fail_at_221(self) -> None:
        for name in ("limits.md", "protocol.md", "modules.md", "data-sources.md", "testing.md"):
            rel = ARCH + name
            with self.subTest(document=name):
                self.assertEqual(hc.rule_a(rel, "x\n" * 220), [])
                self.assertEqual(codes(hc.rule_a(rel, "x\n" * 221)), [(rel, 221, "A")])

    def test_a_document_outside_the_lists_keeps_160(self) -> None:
        rel = ARCH + "dashboard.md"
        self.assertEqual(codes(hc.rule_a(rel, "x\n" * 161)), [(rel, 161, "A")])

    def test_crlf_counts_each_break_once(self) -> None:
        self.assertEqual(hc.rule_a(OBJECTIVES, "x\r\n" * 160), [])
        self.assertEqual(codes(hc.rule_a(OBJECTIVES, "x\r\n" * 161)), [(OBJECTIVES, 161, "A")])

    def test_a_last_line_without_a_break_is_counted(self) -> None:
        self.assertEqual(hc.rule_a(OBJECTIVES, "x\n" * 159 + "y"), [])
        self.assertEqual(codes(hc.rule_a(OBJECTIVES, "x\n" * 160 + "y")), [(OBJECTIVES, 161, "A")])

    def test_blank_lines_count_and_an_empty_file_has_no_lines(self) -> None:
        self.assertEqual(hc.rule_a(OBJECTIVES, ""), [])
        self.assertEqual(hc.split_lines(""), [])
        self.assertEqual(len(hc.split_lines("\n\n")), 2)
        self.assertEqual(codes(hc.rule_a(OBJECTIVES, "\n" * 161)), [(OBJECTIVES, 161, "A")])


class SetTests(FixtureCase):
    """The document set on disk: which documents are read, and what a missing or unreadable one reports."""

    def test_a_document_linked_from_the_map_is_counted_and_an_unlinked_one_is_not(self) -> None:
        row = "| [testing](testing.md) | Checks |"
        index = BASE_FILES[INDEX].replace(row, "| [limits](limits.md) | Limits |\n" + row)
        found = self.check({INDEX: index, ARCH + "limits.md": "x\n" * 221, ARCH + "unlinked.md": "x\n" * 400})
        self.assertEqual(found, [(ARCH + "limits.md", 221, "A")])

    def test_a_map_link_to_a_missing_file_is_one_rule_d_finding(self) -> None:
        row = "| [testing](testing.md) | Checks |"
        index = BASE_FILES[INDEX].replace(row, "| [limits](limits.md) | Limits |\n" + row)
        self.assertEqual(self.check({INDEX: index}), [(INDEX, 8, "D")])

    def test_a_map_link_differing_in_case_is_one_rule_d_finding(self) -> None:
        row = "| [testing](testing.md) | Checks |"
        index = BASE_FILES[INDEX].replace(row, "| [limits](Limits.md) | Limits |\n" + row)
        self.assertEqual(self.check({INDEX: index, ARCH + "limits.md": "x\n"}), [(INDEX, 8, "D")])

    def test_a_document_outside_the_map_is_not_read(self) -> None:
        self.build()
        (self.root / ARCH / "unlinked.md").write_bytes(b"\xff\xfe\n")
        self.assertEqual(codes(hc.check_root(self.root)), [])

    def test_a_missing_fixed_document_fails(self) -> None:
        self.assertEqual(self.check({"README.md": None}), [("README.md", 1, "A")])

    def test_a_missing_claude_md_is_a_missing_document(self) -> None:
        self.assertEqual(self.check({"CLAUDE.md": None}), [("CLAUDE.md", 1, "A")])

    def test_a_renamed_map_heading_fails_the_check(self) -> None:
        self.assertEqual(self.check({INDEX: BASE_FILES[INDEX].replace(MAP_HEADING, "## Map")}), [(INDEX, 1, "A")])

    def test_a_map_with_no_links_fails_the_check(self) -> None:
        index = f"# Architecture index\n\n{MAP_HEADING}\n\nNo links here.\n\n## Change map\n"
        self.assertEqual(self.check({INDEX: index}), [(INDEX, 1, "A")])

    def test_a_missing_index_fails(self) -> None:
        self.assertEqual(self.check({INDEX: None}), [(INDEX, 1, "A")])

    def test_a_document_that_is_not_utf8_fails(self) -> None:
        self.build()
        (self.root / OBJECTIVES).write_bytes(b"\xff\xfe\n")
        self.assertEqual(codes(hc.check_root(self.root)), [(OBJECTIVES, 1, "A")])


class MapTests(unittest.TestCase):
    """The document map: it must hold a link, and only links outside fences and not anchors or schemes name documents."""

    def test_the_set_is_index_the_mapped_documents_and_the_fixed_ones(self) -> None:
        self.assertEqual(hc.document_set(BASE_FILES[INDEX]), BASE_ENTRIES[:3] + ["AGENTS.md", "CLAUDE.md", "README.md"])

    def test_anchors_and_schemes_in_the_map_name_no_document(self) -> None:
        index = BASE_FILES[INDEX].replace("| [testing](testing.md) | Checks |", "| [a](#x) | [b](https://example.com/x.md) |")
        self.assertEqual(hc.map_targets(index), [OBJECTIVES])

    def test_a_map_link_inside_a_fence_does_not_count(self) -> None:
        index = f"# Architecture index\n\n{MAP_HEADING}\n\n```\n| [objectives](objectives.md) |\n```\n"
        self.assertEqual(hc.map_targets(index), [])
        self.assertEqual(codes(hc.rule_map(index)), [(INDEX, 1, "A")])

    def test_a_map_with_links_passes(self) -> None:
        self.assertEqual(hc.rule_map(BASE_FILES[INDEX]), [])

    def test_a_map_without_a_heading_is_a_finding(self) -> None:
        index = "# Architecture index\n\n## Map\n\n| [objectives](objectives.md) |\n"
        self.assertEqual(codes(hc.rule_map(index)), [(INDEX, 1, "A")])

    def test_a_map_without_links_is_a_finding(self) -> None:
        index = f"# Architecture index\n\n{MAP_HEADING}\n\nNo links here.\n"
        self.assertEqual(codes(hc.rule_map(index)), [(INDEX, 1, "A")])


class InternalIdTests(unittest.TestCase):
    """Rule B: internal ids and the decision-log word, case-sensitive, on every line (plain text)."""

    def test_each_prefix_followed_by_a_digit_fails(self) -> None:
        for prefix in ID_PREFIXES:
            with self.subTest(prefix=prefix):
                self.assertEqual(codes(hc.rule_b(OBJECTIVES, f"See {prefix}-8 here.\n")), [(OBJECTIVES, 1, "B")])

    def test_an_id_inside_a_code_fence_fails(self) -> None:
        fenced = f"# Objectives\n\n```\nsee {ID_PREFIXES[0]}-1\n```\n"
        self.assertEqual(codes(hc.rule_b(OBJECTIVES, fenced)), [(OBJECTIVES, 4, "B")])

    def test_the_decision_log_word_fails(self) -> None:
        self.assertEqual(codes(hc.rule_b(OBJECTIVES, f"Read the {LOG_WORD} list.\n")), [(OBJECTIVES, 1, "B")])

    def test_the_allowed_forms_pass(self) -> None:
        for form in ("UTF-8", "D26", "RQ-DATA-01", "#12", "SHA-256", "[decisions](decisions.md)", "decisions"):
            with self.subTest(form=form):
                self.assertEqual(hc.rule_b(OBJECTIVES, f"Use {form}.\n"), [])

    def test_matching_is_case_sensitive_and_needs_a_word_start(self) -> None:
        first = ID_PREFIXES[0]
        self.assertEqual(hc.rule_b(OBJECTIVES, f"see {first.lower()}-8 and X{first}-8\n"), [])

    def test_a_line_with_two_matches_gives_one_finding(self) -> None:
        self.assertEqual(
            codes(hc.rule_b(OBJECTIVES, f"{ID_PREFIXES[0]}-1 and {ID_PREFIXES[1]}-2\n")), [(OBJECTIVES, 1, "B")]
        )


class BacktickedPathTests(unittest.TestCase):
    """Rule C: backticked paths from the project root, judged from plain facts; untouched tokens are not checked."""

    def test_a_missing_file_fails(self) -> None:
        self.assertEqual(codes(scan_c("`harness/architecture/missing.md`\n")), [(OBJECTIVES, 1, "C")])

    def test_a_missing_folder_fails(self) -> None:
        self.assertEqual(codes(scan_c("`tests/missing/`\n")), [(OBJECTIVES, 1, "C")])

    def test_a_token_ending_in_a_slash_must_be_a_folder(self) -> None:
        found = scan_c("`tests/fixtures/approved.json/`\n", ["tests/fixtures/approved.json"])
        self.assertEqual(codes(found), [(OBJECTIVES, 1, "C")])
        self.assertIn("folder", found[0][3])

    def test_an_existing_file_and_folder_pass(self) -> None:
        text = "`tests/fixtures/approved.json` and `tests/fixtures/`\n"
        self.assertEqual(scan_c(text, ["tests/fixtures/approved.json"]), [])

    def test_a_glob_without_a_matching_file_fails(self) -> None:
        self.assertEqual(codes(scan_c("`tests/fixtures/*.json`\n", ["tests/fixtures/readme.txt"])), [(OBJECTIVES, 1, "C")])
        self.assertEqual(codes(scan_c("`tests/missing/*.json`\n")), [(OBJECTIVES, 1, "C")])

    def test_a_glob_with_a_matching_file_passes(self) -> None:
        self.assertEqual(scan_c("`tests/fixtures/*.json`\n", ["tests/fixtures/approved.json"]), [])

    def test_every_skip_list_token_passes(self) -> None:
        for token in SKIP_TOKENS:
            with self.subTest(token=token):
                self.assertEqual(scan_c(f"`{token}`\n"), [])

    def test_tokens_the_selection_rule_drops_are_not_checked(self) -> None:
        text = "`objectives.md` `missing.py` `harness/architecture/notes.zip` `harness/architecture/missing.md and more`\n"
        self.assertEqual(scan_c(text), [])

    def test_each_listed_extension_is_checked(self) -> None:
        for extension in hc.EXTENSIONS:
            with self.subTest(extension=extension):
                self.assertEqual(codes(scan_c(f"`{ARCH}missing{extension}`\n")), [(OBJECTIVES, 1, "C")])

    def test_names_compare_exact_case(self) -> None:
        found = scan_c("`harness/architecture/Objectives.md`\n")
        self.assertEqual(codes(found), [(OBJECTIVES, 1, "C")])
        self.assertIn("case", found[0][3])

    def test_a_token_inside_a_fence_is_skipped(self) -> None:
        self.assertEqual(scan_c("```\n`harness/architecture/missing.md`\n```\n"), [])


class LinkTests(unittest.TestCase):
    """Rule D: links to repository files, anchors, exact case, and no link with a scheme is looked up."""

    def test_a_link_to_a_missing_file_fails(self) -> None:
        self.assertEqual(codes(scan_d("[x](missing.md)\n")), [(OBJECTIVES, 1, "D")])

    def test_a_link_to_an_existing_file_passes(self) -> None:
        self.assertEqual(scan_d("[x](testing.md)\n"), [])

    def test_a_link_is_resolved_from_the_folder_of_its_document(self) -> None:
        self.assertEqual(scan_d("[r](../../README.md)\n"), [])
        self.assertEqual(codes(scan_d("[n](../../nope.md)\n")), [(OBJECTIVES, 1, "D")])

    def test_a_link_above_the_project_root_fails(self) -> None:
        self.assertEqual(codes(scan_d("[x](../../../outside.md)\n")), [(OBJECTIVES, 1, "D")])

    def test_a_link_to_an_existing_folder_passes(self) -> None:
        self.assertEqual(scan_d("[t](../../tests/)\n", ["tests/fixtures/approved.json"]), [])

    def test_a_link_with_a_title_is_read(self) -> None:
        self.assertEqual(scan_d('[x](testing.md "Testing")\n'), [])
        self.assertEqual(codes(scan_d('[x](missing.md "Title")\n')), [(OBJECTIVES, 1, "D")])

    def test_an_existing_heading_in_another_file_passes(self) -> None:
        anchors = {TESTING: frozenset({"browser-checklist"})}
        self.assertEqual(scan_d("[b](testing.md#browser-checklist)\n", anchors=anchors), [])

    def test_a_missing_heading_in_another_file_fails(self) -> None:
        anchors = {TESTING: frozenset({"browser-checklist"})}
        self.assertEqual(codes(scan_d("[b](testing.md#no-such-heading)\n", anchors=anchors)), [(OBJECTIVES, 1, "D")])

    def test_a_heading_in_the_same_file_passes_and_a_missing_one_fails(self) -> None:
        text = "# Objectives\n\n## Goals\n\n[g](#goals)\n[m](#missing)\n"
        self.assertEqual(codes(scan_d(text)), [(OBJECTIVES, 6, "D")])

    def test_a_repeated_heading_gets_a_numbered_anchor(self) -> None:
        text = "# Objectives\n\n## Notes\n\n## Notes\n\n[a](#notes)\n[b](#notes-1)\n"
        self.assertEqual(scan_d(text), [])
        self.assertEqual(codes(scan_d(text + "[c](#notes-2)\n")), [(OBJECTIVES, 9, "D")])

    def test_a_link_differing_in_case_from_the_file_fails_and_says_so(self) -> None:
        found = scan_d("[x](Testing.md)\n")
        self.assertEqual(codes(found), [(OBJECTIVES, 1, "D")])
        self.assertIn("case", found[0][3])

    def test_a_folder_part_differing_in_case_fails(self) -> None:
        found = scan_d("[x](../../Tests/fixtures/approved.json)\n", ["tests/fixtures/approved.json"])
        self.assertEqual(codes(found), [(OBJECTIVES, 1, "D")])

    def test_a_hash_line_inside_a_fence_is_not_a_heading(self) -> None:
        text = "# Objectives\n\n```\n# Hidden\n```\n\n[h](#hidden)\n"
        self.assertEqual(codes(scan_d(text)), [(OBJECTIVES, 7, "D")])

    def test_a_tilde_fence_hides_headings_too(self) -> None:
        self.assertEqual(codes(scan_d("~~~\n# Hidden\n~~~\n\n[h](#hidden)\n")), [(OBJECTIVES, 5, "D")])

    def test_a_link_inside_a_fence_is_not_checked(self) -> None:
        self.assertEqual(scan_d("```\n[x](missing.md)\n```\n"), [])

    def test_a_link_inside_an_inline_code_span_is_not_a_link(self) -> None:
        self.assertEqual(scan_d("`[x](missing.md)`\n"), [])
        self.assertEqual(codes(scan_d("`code` and [x](missing.md)\n")), [(OBJECTIVES, 1, "D")])

    def test_a_link_in_a_two_backtick_code_span_is_not_a_link(self) -> None:
        self.assertEqual(scan_d("``a [x](missing.md)``\n"), [])

    def test_a_one_backtick_opener_closed_by_two_backticks_hides_the_link_as_at_head(self) -> None:
        # Rule D keeps HEAD's span rule: the first backtick of the closing run ends the span, so no link is checked.
        self.assertEqual(scan_d("`a [x](missing.md) ``\n"), [])

    def test_a_reference_definition_is_checked(self) -> None:
        self.assertEqual(scan_d("[r]: testing.md\n\nSee [the testing page][r].\n"), [])
        self.assertEqual(scan_d('[r]: testing.md "Testing"\n'), [])
        self.assertEqual(scan_d("[r]: <testing.md>\n"), [])
        self.assertEqual(codes(scan_d("[r]: docs/missing.md\n")), [(OBJECTIVES, 1, "D")])

    def test_a_reference_definition_with_a_heading_anchor_is_checked(self) -> None:
        anchors = {TESTING: frozenset({"browser-checklist"})}
        self.assertEqual(scan_d("[r]: testing.md#browser-checklist\n", anchors=anchors), [])
        self.assertEqual(codes(scan_d("[r]: testing.md#nope\n", anchors=anchors)), [(OBJECTIVES, 1, "D")])

    def test_a_reference_definition_differing_in_case_fails(self) -> None:
        found = scan_d("[r]: Testing.md\n")
        self.assertEqual(codes(found), [(OBJECTIVES, 1, "D")])
        self.assertIn("case", found[0][3])

    def test_a_reference_definition_inside_a_fence_or_indented_four_spaces_is_not_checked(self) -> None:
        self.assertEqual(scan_d("```\n[r]: missing.md\n```\n"), [])
        self.assertEqual(scan_d("    [r]: missing.md\n"), [])

    def test_inline_and_reference_targets_are_both_found(self) -> None:
        self.assertEqual(hc.link_targets(["[a](x.md)", "[b]: y.md", "`[c](z.md)`"]), [(1, "x.md"), (2, "y.md")])

    def test_a_link_with_a_scheme_is_never_looked_up(self) -> None:
        def refuse(*args: object, **kwargs: object) -> None:
            raise AssertionError("a network function was called")

        text = (
            "[a](https://example.com/page) [b](http://example.com/) [c](mailto:placeholder) [d](ws://localhost/x)\n"
            "[e]: https://example.com/ref\n"
        )
        with (
            mock.patch("socket.socket", side_effect=refuse),
            mock.patch("socket.create_connection", side_effect=refuse),
            mock.patch("urllib.request.urlopen", side_effect=refuse),
            mock.patch("http.client.HTTPConnection", side_effect=refuse),
            mock.patch("http.client.HTTPSConnection", side_effect=refuse),
        ):
            # No facts at all: a scheme link that reached a lookup would raise KeyError.
            found = hc.rule_d(OBJECTIVES, text, {}, {})
        self.assertEqual(found, [])

    def test_the_slug_rule(self) -> None:
        cases = {
            "Keeping these documents true": "keeping-these-documents-true",
            "Rule: `x` (y)": "rule-x-y",
            "Line limits & more": "line-limits--more",
            "Déjà vu": "déjà-vu",
            "Under_score-dash": "under_score-dash",
        }
        for title, slug in cases.items():
            with self.subTest(title=title):
                self.assertEqual(hc.heading_slug(title), slug)

    def test_heading_anchors_skip_fences_and_number_repeats(self) -> None:
        self.assertEqual(hc.heading_anchors("## Notes\n## Notes\n## Notes\n"), {"notes", "notes-1", "notes-2"})
        self.assertEqual(hc.heading_anchors("```\n# Hidden\n```\n~~~\n# Also\n~~~\n"), set())
        self.assertEqual(hc.heading_anchors("#NoSpace\n"), set())


class TreeTests(FixtureCase):
    """The one class that reads the disk: exact names, case-only matches, globs, folders, BOM, and encodings."""

    def tree(self) -> hc.Tree:
        self.build()
        return hc.Tree(self.root)

    def test_a_file_is_found_by_its_exact_name(self) -> None:
        self.assertEqual(self.tree().find(OBJECTIVES), (((OBJECTIVES, "file"),), ()))

    def test_a_name_differing_only_in_case_is_a_folded_match(self) -> None:
        self.assertEqual(self.tree().find("harness/architecture/Objectives.md"), ((), ((OBJECTIVES, "file"),)))

    def test_a_glob_matches_each_name(self) -> None:
        self.build({"tests/fixtures/a.json": "{}\n", "tests/fixtures/b.json": "{}\n"})
        exact, _ = hc.Tree(self.root).find("tests/fixtures/*.json")
        self.assertEqual(sorted(exact), [("tests/fixtures/a.json", "file"), ("tests/fixtures/b.json", "file")])

    def test_a_folder_has_the_kind_dir_and_dot_dot_names_nothing(self) -> None:
        self.build({"tests/fixtures/a.json": "{}\n"})
        tree = hc.Tree(self.root)
        self.assertEqual(tree.find("tests/fixtures"), (((("tests/fixtures", "dir")),), ()))
        self.assertEqual(tree.find("../README.md"), ((), ()))

    def test_read_gives_none_for_a_missing_file_and_text_for_a_present_one(self) -> None:
        tree = self.tree()
        self.assertIsNone(tree.read(ARCH + "missing.md"))
        self.assertEqual(tree.read(OBJECTIVES), "# Objectives\n")

    def test_a_non_utf8_file_raises_on_read(self) -> None:
        self.build()
        (self.root / OBJECTIVES).write_bytes(b"\xff\xfe\n")
        with self.assertRaises(UnicodeDecodeError):
            hc.Tree(self.root).read(OBJECTIVES)

    def test_a_leading_byte_order_mark_is_not_part_of_the_text(self) -> None:
        self.build()
        (self.root / OBJECTIVES).write_bytes("\ufeff# Objectives\n".encode("utf-8"))
        tree = hc.Tree(self.root)
        self.assertEqual(tree.read(OBJECTIVES), "# Objectives\n")
        self.assertEqual(tree.anchors(OBJECTIVES), frozenset({"objectives"}))

    def test_a_document_whose_first_line_is_a_heading_after_a_bom_links_to_it(self) -> None:
        self.build()
        (self.root / OBJECTIVES).write_bytes("\ufeff# Objectives\n\n[t](#objectives)\n".encode("utf-8"))
        self.assertEqual(codes(hc.check_root(self.root)), [])


class AssistantFileTests(unittest.TestCase):
    """Rule E: AGENTS.md has at most 15 lines and links the setup page once it exists; CLAUDE.md has @AGENTS.md."""

    @staticmethod
    def judge(agents: str | None, claude: str | None = None, setup: bool = False) -> Codes:
        entries = BASE_ENTRIES + ([SETUP] if setup else [])
        return codes(hc.rule_e(agents, claude, facts(entries, [SETUP])))

    def test_agents_md_with_15_lines_passes(self) -> None:
        self.assertEqual(self.judge("x\n" * 15), [])

    def test_agents_md_with_16_lines_fails(self) -> None:
        self.assertEqual(self.judge("x\n" * 16), [("AGENTS.md", 16, "E")])

    def test_a_setup_page_that_is_not_linked_fails(self) -> None:
        self.assertEqual(self.judge("# Instructions\n", setup=True), [("AGENTS.md", 1, "E")])

    def test_a_setup_page_linked_from_agents_md_passes(self) -> None:
        agents = "# Instructions\n\nSee [setup](harness/architecture/assistant-setup.md).\n"
        self.assertEqual(self.judge(agents, setup=True), [])

    def test_a_mention_without_a_link_fails(self) -> None:
        self.assertEqual(self.judge("# Instructions\n\nSee assistant-setup.md.\n", setup=True), [("AGENTS.md", 1, "E")])

    def test_a_link_only_inside_a_fence_or_a_code_span_does_not_count(self) -> None:
        fenced = "# Instructions\n\n```\n[setup](harness/architecture/assistant-setup.md)\n```\n"
        spanned = "# Instructions\n\n`[setup](harness/architecture/assistant-setup.md)`\n"
        self.assertEqual(self.judge(fenced, setup=True), [("AGENTS.md", 1, "E")])
        self.assertEqual(self.judge(spanned, setup=True), [("AGENTS.md", 1, "E")])

    def test_no_setup_page_and_no_link_passes(self) -> None:
        self.assertEqual(self.judge("# Instructions\n"), [])

    def test_claude_md_without_the_agents_line_fails(self) -> None:
        self.assertEqual(self.judge(None, "# Claude\n"), [("CLAUDE.md", 1, "E")])

    def test_claude_md_with_the_agents_line_passes_with_crlf(self) -> None:
        self.assertEqual(self.judge(None, "@AGENTS.md\r\n"), [])


SPEC = hc.SPEC_FORM
PR = hc.PR_TEMPLATE
REQS = "requirements-mcp.txt"
HASH_A = "a" * 64
HASH_B = "b" * 64


def spec_form(values: Sequence[str]) -> str:
    """An issue form with one textarea per value; each value is an id line, written as GitHub's form syntax writes it."""
    lines = ["name: Spec", "description: The spec", "body:"]
    for value in values:
        lines += ["  - type: textarea", f"    id: {value}", "    attributes:", "      label: Field"]
    return "\n".join(lines) + "\n"


def id_line(text: str, value: str) -> int:
    """The line number of the id line that holds `value`."""
    return text.split("\n").index(f"    id: {value}") + 1


def pr_template(lines: Sequence[str]) -> str:
    """A pull request template: a heading, the given lines, then a line of other text."""
    return "## Summary\n\n" + "".join(f"{line}\n" for line in lines) + "\nNotes.\n"


def without(values: Sequence[str], value: str) -> list[str]:
    """The values with `value` removed."""
    return [item for item in values if item != value]


class SpecFormTests(FixtureCase):
    """Rule F: the spec form's id values are the 13 spec fields, in order. The rule judges text; check_root reads the file."""

    def test_the_form_file_and_its_values_are_the_spec_fields(self) -> None:
        self.assertEqual(hc.SPEC_FORM, ".github/ISSUE_TEMPLATE/spec.yml")
        self.assertEqual(
            hc.SPEC_FORM_IDS,
            (
                "context", "scope", "behaviour", "acceptance", "tests", "documents", "dependencies", "edge_cases",
                "constraints", "requirements", "privacy", "verification", "decisions",
            ),
        )

    def test_a_good_form_passes(self) -> None:
        self.assertEqual(hc.rule_f(SPEC, spec_form(hc.SPEC_FORM_IDS)), [])
        self.assertEqual(self.check({SPEC: spec_form(hc.SPEC_FORM_IDS)}), [])

    def test_no_form_passes(self) -> None:
        self.assertEqual(self.check(), [])

    def test_a_missing_value_fails_and_names_the_file_and_the_value(self) -> None:
        text = spec_form(without(hc.SPEC_FORM_IDS, "tests"))
        self.build({SPEC: text})
        found = hc.check_root(self.root)
        self.assertEqual(codes(found), [(SPEC, id_line(text, "documents"), "F")])
        self.assertIn("tests", found[0][3])

    def test_an_extra_value_fails_and_names_it(self) -> None:
        text = spec_form([*hc.SPEC_FORM_IDS, "extra"])
        self.build({SPEC: text})
        found = hc.check_root(self.root)
        self.assertEqual(codes(found), [(SPEC, id_line(text, "extra"), "F")])
        self.assertIn("extra", found[0][3])

    def test_a_reordered_list_fails_at_the_first_value_out_of_place(self) -> None:
        text = spec_form(["scope", "context", *hc.SPEC_FORM_IDS[2:]])
        self.build({SPEC: text})
        found = hc.check_root(self.root)
        self.assertEqual(codes(found), [(SPEC, id_line(text, "scope"), "F")])
        self.assertIn("context", found[0][3])

    def test_an_empty_form_fails_on_line_1(self) -> None:
        self.assertEqual(hc.rule_f(SPEC, ""), [(SPEC, 1, "F", "no id: line")])
        self.assertEqual(self.check({SPEC: ""}), [(SPEC, 1, "F")])

    def test_a_form_with_no_id_line_fails(self) -> None:
        self.assertEqual(self.check({SPEC: "name: Spec\nbody:\n"}), [(SPEC, 1, "F")])

    def test_quotes_and_spaces_around_a_value_are_removed(self) -> None:
        lines = [f"id: '{value}'" if index % 2 else f'  id:  "{value}"  ' for index, value in enumerate(hc.SPEC_FORM_IDS)]
        self.assertEqual(hc.rule_f(SPEC, "\n".join(lines) + "\n"), [])

    def test_a_form_that_is_not_utf8_fails_on_line_1(self) -> None:
        self.build({SPEC: "x\n"})
        (self.root / SPEC).write_bytes(b"\xff\xfe\n")
        self.assertEqual(codes(hc.check_root(self.root)), [(SPEC, 1, "F")])

    def test_crlf_and_a_byte_order_mark_give_the_same_result_as_lf(self) -> None:
        text = spec_form(without(hc.SPEC_FORM_IDS, "tests"))
        self.build({SPEC: text})
        lf = codes(hc.check_root(self.root))
        self.build({SPEC: "\ufeff" + text.replace("\n", "\r\n")})
        self.assertEqual(codes(hc.check_root(self.root)), lf)
        self.assertEqual(lf, [(SPEC, id_line(text, "documents"), "F")])
        self.build({SPEC: "\ufeff" + spec_form(hc.SPEC_FORM_IDS).replace("\n", "\r\n")})
        self.assertEqual(hc.check_root(self.root), [])


class PullRequestTemplateTests(FixtureCase):
    """Rule G: the pull request template has the five reviewer lines, each one line after the spaces at its ends go."""

    def test_the_file_and_the_five_lines_are_the_owner_approved_text(self) -> None:
        self.assertEqual(hc.PR_TEMPLATE, ".github/pull_request_template.md")
        self.assertEqual(
            hc.PR_TEMPLATE_LINES,
            (
                "Spec: #<issue number>. Requirement ids this change touches: <ids, or none>.",
                "- [ ] Each test the spec names exists and passes.",
                "- [ ] Each id the spec names is in the requirements list or the decision records.",
                "- [ ] Each document the spec names is changed in this pull request.",
                "- [ ] What was not verified is stated below.",
            ),
        )

    def test_a_good_template_passes_with_extra_lines_and_spaces_around_each_line(self) -> None:
        text = pr_template([f"  {line}  " for line in hc.PR_TEMPLATE_LINES])
        self.assertEqual(hc.rule_g(PR, text), [])
        self.assertEqual(self.check({PR: text}), [])

    def test_a_missing_line_fails_and_names_the_line(self) -> None:
        self.build({PR: pr_template(without(hc.PR_TEMPLATE_LINES, hc.PR_TEMPLATE_LINES[1]))})
        found = hc.check_root(self.root)
        self.assertEqual(codes(found), [(PR, 1, "G")])
        self.assertIn(hc.PR_TEMPLATE_LINES[1], found[0][3])

    def test_a_ticked_checkbox_is_not_the_line(self) -> None:
        lines = list(hc.PR_TEMPLATE_LINES)
        lines[1] = lines[1].replace("[ ]", "[x]")
        self.assertEqual(codes(hc.rule_g(PR, pr_template(lines))), [(PR, 1, "G")])

    def test_no_template_passes(self) -> None:
        self.assertEqual(self.check(), [])

    def test_an_empty_template_fails_once_for_each_line(self) -> None:
        self.assertEqual(self.check({PR: ""}), [(PR, 1, "G")] * len(hc.PR_TEMPLATE_LINES))

    def test_a_template_that_is_not_utf8_fails_on_line_1(self) -> None:
        self.build({PR: "x\n"})
        (self.root / PR).write_bytes(b"\xff\xfe\n")
        self.assertEqual(codes(hc.check_root(self.root)), [(PR, 1, "G")])

    def test_crlf_and_a_byte_order_mark_give_the_same_result_as_lf(self) -> None:
        good = pr_template([f"  {line}  " for line in hc.PR_TEMPLATE_LINES])
        self.build({PR: "\ufeff" + good.replace("\n", "\r\n")})
        self.assertEqual(hc.check_root(self.root), [])
        missing = pr_template(without(hc.PR_TEMPLATE_LINES, hc.PR_TEMPLATE_LINES[1]))
        self.build({PR: missing})
        lf = hc.check_root(self.root)
        self.assertEqual(codes(lf), [(PR, 1, "G")])
        self.build({PR: "\ufeff" + missing.replace("\n", "\r\n")})
        self.assertEqual(hc.check_root(self.root), lf)


class HashedRequirementTests(FixtureCase):
    """Rule H: each requirement of requirements-mcp.txt and requirements-e2e.txt has == and a sha256 hash. The rule judges
    text; check_root reads the files."""

    def test_only_the_two_hashed_files_are_read(self) -> None:
        self.assertEqual(hc.HASHED_REQUIREMENT_FILES, ("requirements-mcp.txt", "requirements-e2e.txt"))

    def test_a_requirement_continued_over_lines_with_two_hashes_passes(self) -> None:
        text = f"name==1.0 \\\n    --hash=sha256:{HASH_A} \\\n    --hash=sha256:{HASH_B}\n"
        self.assertEqual(hc.rule_h(REQS, text), [])
        self.assertEqual(self.check({REQS: text}), [])

    def test_a_requirement_with_no_hash_fails_and_is_named(self) -> None:
        found = hc.rule_h(REQS, f"solo==2.0\nother==1.0 --hash=sha256:{HASH_A}\n")
        self.assertEqual(codes(found), [(REQS, 1, "H")])
        self.assertIn("solo==2.0", found[0][3])

    def test_a_requirement_with_no_double_equals_fails(self) -> None:
        found = hc.rule_h(REQS, f"loose>=1.0 --hash=sha256:{HASH_A}\n")
        self.assertEqual(codes(found), [(REQS, 1, "H")])
        self.assertIn("==", found[0][3])

    def test_a_requirement_whose_only_hash_is_sha512_fails(self) -> None:
        found = hc.rule_h(REQS, f"name==1.0 --hash=sha512:{'c' * 128}\n")
        self.assertEqual(codes(found), [(REQS, 1, "H")])
        self.assertIn("sha256", found[0][3])

    def test_blank_comment_and_option_lines_are_skipped(self) -> None:
        text = "\n   \n# a comment\n-r other-file.txt\n-c constraints.txt\n-e .\n--index-url mirror\n"
        self.assertEqual(hc.rule_h(REQS, text), [])
        self.assertEqual(self.check({REQS: text}), [])

    def test_a_dev_requirements_file_without_hashes_is_not_read(self) -> None:
        self.assertEqual(self.check({"requirements-dev.txt": "name==1.0\n"}), [])

    def test_no_hashed_file_passes_and_an_empty_one_passes(self) -> None:
        self.assertEqual(self.check(), [])
        self.assertEqual(self.check({REQS: ""}), [])

    def test_crlf_and_a_byte_order_mark_give_the_same_result_as_lf(self) -> None:
        text = f"# pinned\nname==1.0 \\\n    --hash=sha256:{HASH_A}\nsolo==2.0\n"
        lf = self.check({REQS: text})
        self.assertEqual(lf, [(REQS, 4, "H")])
        self.assertEqual(self.check({REQS: "\ufeff" + text.replace("\n", "\r\n")}), lf)
        good = f"name==1.0 \\\r\n    --hash=sha256:{HASH_A}\r\n"
        self.assertEqual(self.check({REQS: "\ufeff" + good}), [])

    def test_a_hash_on_its_own_line_leaves_the_requirement_above_without_one(self) -> None:
        self.assertEqual(self.check({REQS: f"name==1.0\n--hash=sha256:{HASH_A}\n"}), [(REQS, 1, "H")])

    def test_a_backslash_on_the_last_line_joins_nothing(self) -> None:
        self.assertEqual(self.check({REQS: f"name==1.0 --hash=sha256:{HASH_A} \\\n"}), [])
        self.assertEqual(self.check({REQS: f"other==2.0 --hash=sha256:{HASH_A}\nname==1.0 \\\n"}), [(REQS, 2, "H")])

    def test_a_failing_requirement_is_reported_at_its_first_physical_line(self) -> None:
        self.assertEqual(self.check({REQS: f"\n\nname==1.0 \\\n    --hash=sha512:{'c' * 128}\n"}), [(REQS, 3, "H")])

    def test_a_hashed_file_that_is_not_utf8_fails_on_line_1(self) -> None:
        self.build({REQS: "x\n"})
        (self.root / REQS).write_bytes(b"\xff\xfe\n")
        self.assertEqual(codes(hc.check_root(self.root)), [(REQS, 1, "H")])

    def test_a_comment_line_ending_in_a_backslash_does_not_join_the_next_line(self) -> None:
        text = "# pinned \\\nname==1.0\n"
        self.assertEqual(codes(hc.rule_h(REQS, text)), [(REQS, 2, "H")])
        self.assertEqual(self.check({REQS: text}), [(REQS, 2, "H")])

    def test_a_hash_in_a_trailing_comment_does_not_count(self) -> None:
        self.assertEqual(codes(hc.rule_h(REQS, f"name==1.0  # --hash=sha256:{HASH_A}\n")), [(REQS, 1, "H")])
        self.assertEqual(hc.rule_h(REQS, f"name==1.0 --hash=sha256:{HASH_A}  # pinned\n"), [])


class EndToEndRuleTests(FixtureCase):
    """Each rule through check_root on a folder tree. A clean tree gives no finding; one planted fault gives exactly one,
    at its file, line and rule letter. Each rule has a case here, so dropping its call from check_root fails a test.
    The findings come back sorted by file, line and rule letter, and a test checks that order."""

    def test_a_clean_tree_has_no_finding(self) -> None:
        self.assertEqual(self.check(), [])

    def test_rule_a_a_document_over_its_limit_is_one_finding(self) -> None:
        self.assertEqual(self.check({OBJECTIVES: "x\n" * 161}), [(OBJECTIVES, 161, "A")])

    def test_rule_b_an_internal_id_is_one_finding(self) -> None:
        text = f"# Objectives\n\nSee {ID_PREFIXES[0]}-8 here.\n"
        self.assertEqual(self.check({OBJECTIVES: text}), [(OBJECTIVES, 3, "B")])

    def test_rule_c_a_backticked_path_to_a_missing_file_is_one_finding(self) -> None:
        text = "# Objectives\n\n`harness/architecture/missing.md`\n"
        self.assertEqual(self.check({OBJECTIVES: text}), [(OBJECTIVES, 3, "C")])

    def test_rule_d_a_link_to_a_missing_file_is_one_finding(self) -> None:
        text = "# Objectives\n\n[missing](missing.md)\n"
        self.assertEqual(self.check({OBJECTIVES: text}), [(OBJECTIVES, 3, "D")])

    def test_rule_e_agents_md_of_16_lines_is_one_finding(self) -> None:
        self.assertEqual(self.check({"AGENTS.md": "x\n" * 16}), [("AGENTS.md", 16, "E")])

    def test_rule_e_a_setup_page_present_but_not_linked_is_one_finding(self) -> None:
        self.assertEqual(self.check({SETUP: "# Setup\n"}), [("AGENTS.md", 1, "E")])

    def test_rule_e_claude_md_without_the_agents_line_is_one_finding(self) -> None:
        self.assertEqual(self.check({"CLAUDE.md": "# Claude\n"}), [("CLAUDE.md", 1, "E")])

    def test_rule_d_an_existing_anchor_in_another_file_passes_and_a_missing_one_is_one_finding(self) -> None:
        text = "# Objectives\n\n[existing](other.md#existing-heading)\n[missing](other.md#missing-heading)\n"
        other = "# Other\n\n## Existing heading\n"
        self.assertEqual(self.check({OBJECTIVES: text, ARCH + "other.md": other}), [(OBJECTIVES, 4, "D")])

    def test_findings_come_back_sorted_by_file_line_and_rule(self) -> None:
        # The rules collect line 5 (rule B) before line 3 (rule C), and AGENTS.md (rule E) last. The expected list is
        # sorted, so an unsorted result differs from it.
        text = f"# Objectives\n\n`harness/architecture/missing.md`\n\nSee {ID_PREFIXES[0]}-8 here.\n"
        self.assertEqual(
            self.check({OBJECTIVES: text, "AGENTS.md": "x\n" * 16}),
            [("AGENTS.md", 16, "E"), (OBJECTIVES, 3, "C"), (OBJECTIVES, 5, "B")],
        )

    def test_rule_f_a_spec_form_missing_a_value_is_one_finding(self) -> None:
        text = spec_form(without(hc.SPEC_FORM_IDS, "tests"))
        self.assertEqual(self.check({SPEC: text}), [(SPEC, id_line(text, "documents"), "F")])

    def test_rule_g_a_template_missing_a_line_is_one_finding(self) -> None:
        self.assertEqual(self.check({PR: pr_template(hc.PR_TEMPLATE_LINES[:-1])}), [(PR, 1, "G")])

    def test_rule_h_a_requirement_without_a_hash_is_one_finding(self) -> None:
        self.assertEqual(self.check({"requirements-e2e.txt": "name==1.0\n"}), [("requirements-e2e.txt", 1, "H")])

    def test_rule_i_a_row_naming_no_test_is_one_finding(self) -> None:
        row = data_row(verified="NoSuchTest.test_page; review")
        self.assertEqual(
            self.check({REQ_DOC: requirement_file(rows_with(6, row))}, base=REQUIREMENT_BASE), [(REQ_DOC, 12, "I")]
        )

    def test_rule_j_a_repeated_decision_number_is_one_finding(self) -> None:
        changes = {DECISION_2_DOC: "# Decisions 2\n\n## D2. Again\n\nText.\n"}
        self.assertEqual(self.check(changes, base=REQUIREMENT_BASE), [(DECISION_2_DOC, 3, "J")])

    def test_rule_k_a_changed_statement_without_an_entry_is_one_finding(self) -> None:
        changed = data_row(statement="The page shows one reading from the thermal zone")
        copies = {REQ_DOC: REQUIREMENT_GOOD, HISTORY_DOC: "# Requirement history\n"}
        found = self.run_check(
            {REQ_DOC: requirement_file(rows_with(6, changed))},
            base=REQUIREMENT_BASE,
            base_ref="main",
            run=git_fake(copies),
        )
        self.assertEqual(codes(found), [(REQ_DOC, 12, "K")])


# Rules I, J and K. A requirement fixture is REQUIREMENT_BASE with changes: a constraints heading, an objectives goals
# table and a non-goals table with the Id column, an index map, two decision files, testing.md, a test file and the good
# requirement table. The base comparison runs through git_fake, so no test runs git.

REQ_DOC = hc.REQUIREMENTS
HISTORY_DOC = hc.REQUIREMENT_HISTORY
CONSTRAINTS_DOC = hc.CONSTRAINTS
DECISION_DOC, DECISION_2_DOC = hc.DECISION_FILES
TEST_SAMPLE = "tests/test_sample.py"
NOTE_SKIPPED = "note: base comparison skipped: GITHUB_BASE_REF is not set, so this is not a pull request run"
REQUIREMENT_INDEX = (
    "# Architecture index\n\n## Document map\n\n| Document | Answers |\n|---|---|\n"
    "| [constraints](constraints.md) | Rules |\n| [objectives](objectives.md) | Goals |\n"
    "| [testing](testing.md) | Checks |\n| [decisions](decisions.md) | Why |\n"
    "| [decisions 2](decisions-2.md) | Why |\n\n## Change map\n"
)
THERMAL_STATEMENT = "The page shows one reading from the thermal zone"


def requirement_file(rows: Sequence[str], extra: str = "") -> str:
    """A requirement file: a title, one heading, the required header and separator, the rows, then `extra` text."""
    header = "| Id | Statement or pointer | Status | Source | Verified by |\n|---|---|---|---|---|\n"
    return "# Requirements\n\n## Constraints\n" + header + "".join(f"{row}\n" for row in rows) + extra


def data_row(
    statement: str = "The page shows one reading from the firmware",
    status: str = "proposed",
    source: str = "D2; C1",
    verified: str = "planned: tests/test_sample.py; review",
) -> str:
    """The RQ-DATA-01 row, with the cells a test changes."""
    return f"| RQ-DATA-01 | {statement} | {status} | {source} | {verified} |"


# The rows start at line 6 of requirement_file; the row at index n is on line 6 + n.
REQUIREMENT_ROWS: tuple[str, ...] = (
    "| C1 | Standard library only, nothing from the internet | decided | constraints.md C1; D1 | "
    "HttpRoutesTest.test_page_is_served; planned: tests/test_sample.py |",
    "| C2 | Pointer: constraints.md C2 | built | constraints.md C2 | ScriptRunTests.test_help_states_the_rules |",
    "| C4 | Pointer: constraints.md C4 | built | constraints.md C4 | review |",
    "| G1 | Light beside a game | built | objectives.md G1 | by hand (testing.md, Overhead budget) |",
    "| NG1 | FPS or frame times | built | objectives.md non-goals; D1 | review |",
    "| NG2 | Fixing lag | built | objectives.md non-goals | review (note: kept for the test) |",
    data_row(),
)
REQUIREMENT_GOOD = requirement_file(REQUIREMENT_ROWS)
REQUIREMENT_BASE: dict[str, str] = {
    **BASE_FILES,
    INDEX: REQUIREMENT_INDEX,
    CONSTRAINTS_DOC: (
        "# Constraints\n\n## C1. Standard library only, nothing from the internet\n\nText.\n\n"
        "## C2. No admin rights, never elevate\n\nText.\n\n## C4. Listen on 127.0.0.1 only\n\nText.\n"
    ),
    OBJECTIVES: (
        "# Objectives\n\n## Goals\n| Id | Goal | Measurable target | How it is checked |\n|---|---|---|---|\n"
        "| G1 | Light beside a game | Under 1 % | By hand |\n\n"
        "## Non-goals, and why\n| Not a goal | Why | Id |\n|---|---|---|\n"
        "| FPS or frame times | Needs tools | NG1 |\n| Fixing lag | The monitor observes | NG2 |\n"
    ),
    TESTING: "# Testing\n\n## Overhead budget\n\nText.\n\n## Browser checklist\n\nText.\n",
    DECISION_DOC: "# Decisions\n\n## D1. Standard library only\n\nText.\n\n## D2. No admin rights in the monitor\n\nText.\n",
    DECISION_2_DOC: "# Decisions 2\n\n## D3. A later decision\n\nText.\nStatus: built\n",
    REQ_DOC: REQUIREMENT_GOOD,
    HISTORY_DOC: "# Requirement history\n",
    TEST_SAMPLE: (
        "class HttpRoutesTest:\n    def test_page_is_served(self) -> None:\n        pass\n\n\n"
        "class ScriptRunTests:\n    def test_help_states_the_rules(self) -> None:\n        pass\n"
    ),
}


def rows_with(index: int, row: str) -> list[str]:
    """The good rows with the row at `index` replaced."""
    rows = list(REQUIREMENT_ROWS)
    rows[index] = row
    return rows


def git_fake(
    copies: Mapping[str, str],
    rev_code: int = 0,
    calls: list[list[str]] | None = None,
    error: BaseException | None = None,
    ls_code: int = 0,
) -> hc.GitRunner:
    """A git runner that answers the reader's calls from `copies`, the base files at origin/main by path. It records each
    call in `calls` when that is a list, and raises `error` when one is given. ls-tree lists a path when `copies` holds
    it; `ls_code` is its exit code, 0 unless a test makes the listing fail."""

    def run(args: Sequence[str], root: Path) -> tuple[int, str]:
        if calls is not None:
            calls.append(list(args))
        if error is not None:
            raise error
        if args[0] == "rev-parse":
            return rev_code, ""
        if args[0] == "ls-tree":
            return ls_code, (args[-1] + "\n" if args[-1] in copies else "")
        path = args[-1].split(":", 1)[1]
        if args[0] == "show":
            return 0, copies[path]
        raise AssertionError(f"unexpected git call {list(args)}")

    return run


class RequirementTableTests(FixtureCase):
    """Rule I through check_root: the good table passes, and each bad fixture gives findings on its row's line only."""

    base = REQUIREMENT_BASE

    def named_id_row_fails(self, header: str, row: str) -> None:
        """One finding, on row 16, for a row under `header` that names an id."""
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, f"\n{header}\n|---|---|\n{row}\n")})
        self.assertEqual(codes(found), [(REQ_DOC, 16, "I")], [item[3] for item in found])
        self.assertEqual(found[0][3], NAMED_ID_ROW)

    def assert_row_fails(self, rows: Sequence[str], index: int, fragment: str, extra: str = "") -> None:
        found = self.run_check({REQ_DOC: requirement_file(rows, extra)})
        self.assertEqual(set(codes(found)), {(REQ_DOC, 6 + index, "I")}, [item[3] for item in found])
        self.assertTrue(any(fragment in item[3] for item in found), [item[3] for item in found])

    def test_the_good_table_passes(self) -> None:
        self.assertEqual(self.check(), [])

    def test_the_required_header_and_the_file_names_are_pinned(self) -> None:
        self.assertEqual(hc.REQUIREMENT_COLUMNS, ("Id", "Statement or pointer", "Status", "Source", "Verified by"))
        self.assertEqual(hc.REQUIREMENT_HEADER, "| Id | Statement or pointer | Status | Source | Verified by |")
        self.assertEqual(hc.REQUIREMENTS, "harness/architecture/requirements.md")

    def test_a_built_row_with_no_test_by_hand_or_review_fails(self) -> None:
        row = "| C2 | Pointer: constraints.md C2 | built | constraints.md C2 | planned: tests/test_sample.py |"
        self.assert_row_fails(rows_with(1, row), 1, "built row needs")

    def test_a_row_whose_entries_are_only_ids_fails(self) -> None:
        self.assert_row_fails(rows_with(6, data_row(verified="C1, C2")), 6, "lists only ids")

    def test_planned_on_a_built_row_fails(self) -> None:
        row = (
            "| C2 | Pointer: constraints.md C2 | built | constraints.md C2 "
            "| ScriptRunTests.test_help_states_the_rules; planned: tests/test_sample.py |"
        )
        self.assert_row_fails(rows_with(1, row), 1, "planned: is not allowed")

    def test_planned_outside_the_four_folders_fails(self) -> None:
        verified = "planned: src/test_sample.py; review"
        self.assert_row_fails(rows_with(6, data_row(verified=verified)), 6, "src/test_sample.py")

    def test_a_name_with_no_definition_fails(self) -> None:
        self.assert_row_fails(rows_with(6, data_row(verified="NoSuchTest.test_page; review")), 6, "NoSuchTest.test_page")

    def test_a_by_hand_heading_missing_from_testing_md_fails(self) -> None:
        row = "| G1 | Light beside a game | built | objectives.md G1 | by hand (testing.md, No such heading) |"
        self.assert_row_fails(rows_with(3, row), 3, "No such heading")

    def test_other_entry_text_fails(self) -> None:
        self.assert_row_fails(rows_with(6, data_row(verified="looks fine; review")), 6, "looks fine")

    def test_a_planned_path_that_leaves_its_folder_or_is_a_folder_fails(self) -> None:
        cases = (
            ("planned: tests/../docs/x.py; review", "leaves its folder"),
            ("planned: tests/; review", "is a folder, not a file"),
        )
        for verified, fragment in cases:
            with self.subTest(verified=verified):
                self.assert_row_fails(rows_with(6, data_row(verified=verified)), 6, fragment)

    def test_a_source_with_a_leading_zero_or_d0_fails(self) -> None:
        cases = (("limits.md; D01", "leading zero"), ("D0; C1", "D0 does not exist"))
        for source, fragment in cases:
            with self.subTest(source=source):
                self.assert_row_fails(rows_with(6, data_row(source=source)), 6, fragment)

    def test_a_leading_zero_resolves_to_the_canonical_decision(self) -> None:
        found = self.run_check({REQ_DOC: requirement_file(rows_with(6, data_row(source="D01; C1")))})
        self.assertEqual(set(codes(found)), {(REQ_DOC, 12, "I")})
        self.assertFalse(any("names no document of the map" in item[3] for item in found), [item[3] for item in found])

    def test_a_cell_count_finding_names_the_row_id(self) -> None:
        self.assert_row_fails(rows_with(6, "| RQ-DATA-01 | statement | proposed | D2; C1 |"), 6, "RQ-DATA-01: row has 4")

    def test_a_header_whose_first_cell_is_id_in_another_case_is_a_requirement_table(self) -> None:
        text = requirement_file(rows_with(6, data_row(verified="looks fine; review")))
        text = text.replace("| Id | Statement or pointer", "| ID | Statement or pointer", 1)
        found = self.run_check({REQ_DOC: text})
        self.assertEqual(set(codes(found)), {(REQ_DOC, 4, "I"), (REQ_DOC, 12, "I")})
        self.assertTrue(any("differs from the required header" in item[3] for item in found), [item[3] for item in found])

    def test_a_requirement_row_after_a_blank_line_fails(self) -> None:
        extra = "\n| RQ-OPS-02 | A row after a blank line | decided | D2 | review |\n"
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)})
        self.assertEqual(codes(found), [(REQ_DOC, 14, "I")])
        self.assertIn("a table row outside a table: a blank line ends a table", found[0][3])

    def test_prose_with_a_bare_bar_fails(self) -> None:
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, "\nUse a | in a shell pipeline.\n")})
        self.assertEqual(codes(found), [(REQ_DOC, 14, "I")])
        self.assertIn("a line with a | must be a table line starting with |", found[0][3])

    def test_prose_with_the_bar_in_backticks_passes(self) -> None:
        extra = "\nUse a `|` in a shell pipeline, such as `grep x | wc -l`.\n"
        self.assertEqual(self.check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)}), [])

    def test_prose_with_an_escaped_bar_passes(self) -> None:
        extra = "\nUse a \\| in prose.\n"
        self.assertEqual(self.check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)}), [])

    def test_a_bar_after_a_double_backtick_run_that_opens_no_span_is_prose(self) -> None:
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, "\n`` a | b ` text\n")})
        self.assertEqual(codes(found), [(REQ_DOC, 14, "I")])
        self.assertIn("a line with a | must be a table line starting with |", found[0][3])

    def test_a_bar_in_a_double_backtick_span_passes(self) -> None:
        extra = "\n``a | b`` text\n"
        self.assertEqual(self.check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)}), [])

    def test_a_bar_less_table_fails_on_every_bar_line(self) -> None:
        extra = (
            "\nId | Statement or pointer | Status | Source | Verified by\n"
            "--- | --- | --- | --- | ---\n"
            "RQ-OPS-02 | A row | decided | D2 | review\n"
        )
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)})
        self.assertEqual(set(codes(found)), {(REQ_DOC, 14, "I"), (REQ_DOC, 15, "I"), (REQ_DOC, 16, "I")})

    def test_a_bar_less_line_directly_under_a_table_fails(self) -> None:
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, "RQ-OPS-03 The page shows 3 things\n")})
        self.assertEqual(codes(found), [(REQ_DOC, 13, "I")])
        self.assertIn("a blank line must follow a table: GitHub reads this line as a row", found[0][3])

    def test_the_same_bar_less_line_after_a_blank_line_passes(self) -> None:
        extra = "\nRQ-OPS-03 The page shows 3 things and it is done\n"
        self.assertEqual(self.check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)}), [])

    def test_an_id_table_followed_by_a_blank_line_passes(self) -> None:
        extra = "\n| Id | Form |\n|---|---|\n| a | b |\n| c | d |\n\nUse prose here.\n"
        self.assertEqual(self.check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)}), [])

    def test_a_table_directly_after_another_table_fails(self) -> None:
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, "| Id | Form |\n|---|---|\n| a | b |\n")})
        self.assertEqual(codes(found), [(REQ_DOC, 13, "I")])

    def test_an_explanatory_two_column_id_table_is_not_read(self) -> None:
        extra = "\n| Id | Form |\n|---|---|\n| a | b |\n| c | d |\n"
        self.assertEqual(self.check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)}), [])

    def test_a_five_cell_table_of_another_kind_is_not_read(self) -> None:
        extra = "\n| Key | Form | Notes | Extra | More |\n|---|---|---|---|---|\n| a | b | c | d | e |\n"
        self.assertEqual(self.check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)}), [])

    def test_an_identifier_header_with_the_required_cells_is_read(self) -> None:
        text = requirement_file(rows_with(6, data_row(verified="looks fine; review")))
        text = text.replace("| Id | Statement or pointer", "| Identifier | Statement or pointer", 1)
        found = self.run_check({REQ_DOC: text})
        self.assertEqual(set(codes(found)), {(REQ_DOC, 4, "I"), (REQ_DOC, 12, "I")})
        self.assertTrue(any("differs from the required header" in item[3] for item in found))

    def test_a_key_header_with_the_required_cells_is_read(self) -> None:
        text = requirement_file(rows_with(6, data_row(verified="looks fine; review")))
        text = text.replace("| Id | Statement or pointer", "| Key | Statement or pointer", 1)
        found = self.run_check({REQ_DOC: text})
        self.assertEqual(set(codes(found)), {(REQ_DOC, 4, "I"), (REQ_DOC, 12, "I")})

    def test_a_planned_folder_path_with_a_trailing_slash_fails(self) -> None:
        self.assert_row_fails(rows_with(6, data_row(verified="planned: tests/sub/; review")), 6, "is a folder, not a file")

    def test_an_identifier_table_with_other_columns_is_read(self) -> None:
        extra = "\n| Identifier | Form | Notes | Extra | More |\n|---|---|---|---|---|\n| a | b | c | d | e |\n"
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)})
        self.assertEqual(set(codes(found)), {(REQ_DOC, 14, "I"), (REQ_DOC, 16, "I")})

    def test_an_id_header_of_another_cell_count_is_read_and_fails_on_its_header_and_row(self) -> None:
        cases = (
            ("| Id | Statement or pointer | Status |", "| RQ-OPS-02 | A row | decided |", "row has 3 cells"),
            (
                "| Id | Statement or pointer | Status | Source |",
                "| RQ-OPS-02 | A row | decided | D2 |",
                "row has 4 cells",
            ),
            (
                "| Id | Statement or pointer | Status | Source | Verified by | Notes |",
                "| RQ-OPS-02 | A row | decided | D2 | review | x |",
                "row has 6 cells",
            ),
        )
        for header, row, fragment in cases:
            with self.subTest(header=header):
                separator = "|" + "---|" * (header.count("|") - 1)
                extra = f"\n{header}\n{separator}\n{row}\n"
                found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)})
                messages = [item[3] for item in found]
                self.assertEqual(set(codes(found)), {(REQ_DOC, 14, "I"), (REQ_DOC, 16, "I")}, messages)
                self.assertTrue(any("differs from the required header" in message for message in messages), messages)
                self.assertTrue(any(f"RQ-OPS-02: {fragment}" in message for message in messages), messages)

    def test_cells_two_to_five_in_lower_case_under_a_key_header_are_read(self) -> None:
        text = requirement_file(rows_with(6, data_row(verified="looks fine; review")))
        text = text.replace(
            "| Id | Statement or pointer | Status | Source | Verified by |",
            "| Key | statement or pointer | status | source | verified by |",
            1,
        )
        found = self.run_check({REQ_DOC: text})
        self.assertEqual(set(codes(found)), {(REQ_DOC, 4, "I"), (REQ_DOC, 12, "I")})

    def test_an_escaped_bar_stays_in_its_cell_and_the_row_passes(self) -> None:
        escaped = rows_with(6, data_row(statement="a \\| b replay"))
        self.assertEqual(self.check({REQ_DOC: requirement_file(escaped)}), [])

    def test_a_bare_bar_in_a_statement_gives_the_cell_count_finding(self) -> None:
        bare = rows_with(6, data_row(statement="a | b replay"))
        self.assert_row_fails(bare, 6, "RQ-DATA-01: row has 6 cells, expected 5")

    def test_a_bad_row_under_an_id_header_with_two_cells_fails(self) -> None:
        extra = "\n| Id | Statement or pointer |\n|---|---|\n| RQ-OPS-02 | A row | done | D2 | review |\n"
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)})
        self.assertEqual(codes(found), [(REQ_DOC, 16, "I")])
        self.assertIn("RQ-OPS-02: Status 'done'", found[0][3])

    def test_a_bad_row_under_a_decorated_or_empty_first_header_cell_fails(self) -> None:
        headers = (
            "| `Id` | Statement | Status | Source | Notes |",
            "| **Id** | Statement | Status | Source | Notes |",
            "| Id: | Statement | Status | Source | Notes |",
            "|  | Statement | Status | Source | Notes |",
        )
        for header in headers:
            with self.subTest(header=header):
                extra = f"\n{header}\n|---|---|---|---|---|\n| RQ-OPS-02 | A row | done | D2 | review |\n"
                found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)})
                self.assertEqual(codes(found), [(REQ_DOC, 16, "I")], [item[3] for item in found])
                self.assertIn("RQ-OPS-02: Status 'done'", found[0][3])

    def test_a_bold_id_fails_as_an_id_written_bare(self) -> None:
        row = (
            "| **RQ-DATA-01** | The page shows one reading from the firmware | proposed | D2; C1 "
            "| planned: tests/test_sample.py; review |"
        )
        self.assert_row_fails(rows_with(6, row), 6, "an id is written bare")

    def test_a_two_cell_id_table_with_a_row_under_an_id_fails_on_that_row(self) -> None:
        extra = "\n| Id | Form |\n|---|---|\n| c1 | b |\n"
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)})
        self.assertEqual(codes(found), [(REQ_DOC, 16, "I")])
        self.assertIn("c1: row has 2 cells, expected 5", found[0][3])

    def test_an_explanatory_table_that_names_ids_in_its_rows_fails(self) -> None:
        extra = "\n| Id | Form |\n|---|---|\n| C | C1 to C14 |\n| RQ | RQ-DATA-01 |\n"
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)})
        self.assertEqual(set(codes(found)), {(REQ_DOC, 16, "I"), (REQ_DOC, 17, "I")})
        self.assertTrue(all(item[3] == NAMED_ID_ROW for item in found), [item[3] for item in found])

    def test_a_backtick_opener_whose_info_string_holds_a_backtick_is_not_a_fence(self) -> None:
        table = (
            "| Id | Statement or pointer | Status | Source | Verified by |\n|---|---|---|---|---|\n"
            "| RQ-OPS-02 | A row | done | D2 | review |\n"
        )
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, "\n```x`y\n\n" + table)})
        self.assertEqual(codes(found), [(REQ_DOC, 18, "I")])
        # A backtick opener with no backtick in its info string still opens a fence, which hides the table.
        self.assertEqual(self.check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, "\n```x\n\n" + table)}), [])

    def test_a_backticked_id_in_a_two_cell_table_is_an_id_written_bare(self) -> None:
        extra = "\n| Id | Form |\n|---|---|\n| `c4` | b |\n"
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)})
        messages = [item[3] for item in found]
        self.assertTrue(any("an id is written bare" in message for message in messages), messages)

    def test_a_heading_directly_under_a_table_is_a_finding_without_the_github_reading(self) -> None:
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, "## Notes\n")})
        self.assertEqual(codes(found), [(REQ_DOC, 13, "I")])
        self.assertEqual(found[0][3], "a blank line must follow a table")

    def test_a_heading_indented_four_spaces_under_a_table_gets_the_row_wording(self) -> None:
        for indent in ("", " ", "   "):
            with self.subTest(indent=len(indent)):
                found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, f"{indent}## Notes\n")})
                self.assertEqual(codes(found), [(REQ_DOC, 13, "I")])
                self.assertEqual(found[0][3], "a blank line must follow a table")
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, "    ## Notes\n")})
        self.assertEqual(codes(found), [(REQ_DOC, 13, "I")])
        self.assertEqual(found[0][3], "a blank line must follow a table: GitHub reads this line as a row")

    def test_another_tables_header_directly_after_rows_gets_the_row_wording(self) -> None:
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, "| Id | Form |\n|---|---|\n| a | b |\n")})
        self.assertEqual(codes(found), [(REQ_DOC, 13, "I")])
        self.assertEqual(found[0][3], "a blank line must follow a table: GitHub reads this line as a row")

    def test_a_trailing_period_after_an_id_in_a_row_fails(self) -> None:
        self.named_id_row_fails("| Ref | Note |", "| RQ-OPS-06. | A note |")

    def test_a_trailing_colon_after_an_id_in_a_row_fails(self) -> None:
        self.named_id_row_fails("| Ref | Note |", "| RQ-OPS-07: | A note |")

    def test_an_id_with_a_suffix_in_a_row_fails(self) -> None:
        self.named_id_row_fails("| Ref | Note |", "| RQ-OPS-16-A | A note |")

    def test_a_space_before_the_colon_after_an_id_in_a_row_fails(self) -> None:
        self.named_id_row_fails("| Ref | Note |", "| RQ-OPS-18 : | A note |")

    def test_an_id_inside_a_link_in_a_row_fails(self) -> None:
        self.named_id_row_fails("| Ref | Note |", "| [RQ-OPS-08](x.md) | A note |")

    def test_an_id_inside_an_html_tag_in_a_row_fails(self) -> None:
        self.named_id_row_fails("| Ref | Note |", "| <b>RQ-OPS-09</b> | A note |")

    def test_an_empty_first_cell_with_the_id_in_cell_two_fails(self) -> None:
        self.named_id_row_fails("| Ref | Note |", "|  | RQ-OPS-11 |")

    def test_an_id_after_prose_in_the_first_cell_fails(self) -> None:
        self.named_id_row_fails("| Ref | Note |", "| see RQ-OPS-21 | A note |")

    def test_an_id_in_inline_code_in_a_later_cell_fails(self) -> None:
        self.named_id_row_fails("| Ref | Note |", "| Data | `RQ-OPS-22` |")

    def test_an_id_in_the_header_of_another_table_fails(self) -> None:
        extra = "\n| RQ-OPS-01 | Note |\n|---|---|\n| a | b |\n"
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)})
        self.assertEqual(codes(found), [(REQ_DOC, 14, "I")])
        self.assertEqual(found[0][3], NAMED_ID_ROW)

    def test_a_decorated_id_in_a_non_requirement_table_is_reported_once(self) -> None:
        extra = "\n| Ref | Note |\n|---|---|\n| **RQ-OPS-13** | A note |\n"
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)})
        messages = [item[3] for item in found]
        self.assertEqual(sum("an id is written bare" in message for message in messages), 1, messages)
        self.assertNotIn(NAMED_ID_ROW, messages)

    def test_plain_words_that_look_like_ids_do_not_match(self) -> None:
        extra = "\n| Ref | Note |\n|---|---|\n| NG | C and G, not MAC5 or ABC12, NG alone |\n"
        self.assertEqual(self.check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)}), [])

    def test_a_requirement_row_naming_ids_in_later_cells_passes(self) -> None:
        row = "| RQ-OPS-02 | The page shows one reading | superseded by RQ-DATA-01 | constraints.md C3; D2 | review |"
        self.assertEqual(self.check({REQ_DOC: requirement_file([*REQUIREMENT_ROWS, row])}), [])

    def test_an_explanatory_table_without_ids_passes(self) -> None:
        extra = "\n| Area | Notes |\n|---|---|\n| Data | Two lines of prose |\n"
        self.assertEqual(self.check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)}), [])

    def test_an_explanatory_table_with_an_id_list_in_its_second_column_fails(self) -> None:
        self.named_id_row_fails("| Area | Ids |", "| Data | RQ-DATA-01, RQ-DATA-02 |")

    def test_c_g_and_ng_words_with_a_letter_or_a_dot_digit_after_the_digits_do_not_match(self) -> None:
        extra = "\n| Ref | Note |\n|---|---|\n| a | C0FFEE, C4D, C2C, C3PO, C1.5, G2.0 and NG2.1 |\n"
        self.assertEqual(self.check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)}), [])

    def test_an_id_followed_by_punctuation_or_an_underscore_still_matches(self) -> None:
        for cell in ("C4.", "C4:", "(C4)", "C4/G5", "C4_x", "NG11", "**C4**", "see C4"):
            with self.subTest(cell=cell):
                self.named_id_row_fails("| Ref | Note |", f"| a | {cell} |")

    def test_an_rq_id_with_a_letter_or_a_dot_after_it_still_matches(self) -> None:
        for cell in ("RQ-OPS-01a", "RQ-OPS-16-A", "RQ-OPS-06."):
            with self.subTest(cell=cell):
                self.named_id_row_fails("| Ref | Note |", f"| a | {cell} |")

    def test_a_lower_case_rq_id_in_a_non_requirement_table_fails(self) -> None:
        self.named_id_row_fails("| Ref | Note |", "| a | see rq-ops-32 |")

    def test_a_lower_case_c_g_or_ng_id_in_a_non_requirement_table_fails(self) -> None:
        for cell in ("c4", "g2", "ng11"):
            with self.subTest(cell=cell):
                self.named_id_row_fails("| Ref | Note |", f"| a | see {cell} |")

    def test_a_multi_digit_c_g_or_ng_id_followed_by_a_letter_does_not_match(self) -> None:
        for cell in ("C12X", "G20x", "NG14D"):
            with self.subTest(cell=cell):
                extra = f"\n| Ref | Note |\n|---|---|\n| a | {cell} |\n"
                self.assertEqual(self.check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, extra)}), [])

    def test_a_line_with_a_bar_that_does_not_start_with_one_fails(self) -> None:
        rows = [*REQUIREMENT_ROWS, "RQ-OPS-01 | Changes are specified first | decided | D2 | review |"]
        found = self.run_check({REQ_DOC: requirement_file(rows)})
        messages = [item[3] for item in found]
        self.assertEqual(set(codes(found)), {(REQ_DOC, 13, "I")})
        self.assertTrue(any("a line with a | must be a table line starting with |" in m for m in messages), messages)
        self.assertTrue(any("a blank line must follow a table" in m for m in messages), messages)

    def test_a_pointer_that_is_neither_the_home_title_nor_pointer_fails_for_c_g_and_ng(self) -> None:
        cases = (
            (0, "| C1 | Something else | decided | constraints.md C1; D1 | review |"),
            (3, "| G1 | Something else | built | objectives.md G1 | review |"),
            (4, "| NG1 | Something else | built | objectives.md non-goals; D1 | review |"),
        )
        for index, row in cases:
            with self.subTest(row=row):
                self.assert_row_fails(rows_with(index, row), index, "neither the home title")

    def test_a_c_cell_equal_to_a_home_title_with_a_digit_fails(self) -> None:
        row = "| C4 | Listen on 127.0.0.1 only | built | constraints.md C4 | review |"
        self.assert_row_fails(rows_with(2, row), 2, "digit")

    def test_a_digit_in_a_statement_fails(self) -> None:
        self.assert_row_fails(rows_with(6, data_row(statement="The page shows 1 reading")), 6, "holds a digit")

    def test_a_source_with_no_map_document_and_no_decision_fails(self) -> None:
        self.assert_row_fails(rows_with(6, data_row(source="nowhere; D99")), 6, "D99")

    def test_an_unknown_md_in_source_fails(self) -> None:
        self.assert_row_fails(rows_with(6, data_row(source="unknown.md; D2")), 6, "unknown.md")

    def test_a_status_outside_the_list_fails(self) -> None:
        self.assert_row_fails(rows_with(6, data_row(status="maybe")), 6, "maybe")

    def test_superseded_by_naming_no_row_fails(self) -> None:
        self.assert_row_fails(rows_with(6, data_row(status="superseded by RQ-DATA-99")), 6, "RQ-DATA-99")

    def test_a_decorated_id_that_repeats_a_bare_id_is_also_a_duplicate(self) -> None:
        row = "| **RQ-DATA-01** | The page shows one reading from the firmware | proposed | D2; C1 | planned: tests/test_sample.py; review |"
        found = self.run_check({REQ_DOC: requirement_file(rows_with(0, row))})
        messages = [item[3] for item in found]
        self.assertTrue(any("an id is written bare" in message for message in messages), messages)
        self.assertTrue(any("duplicate id" in message for message in messages), messages)

    def test_a_duplicate_id_fails(self) -> None:
        duplicate = "| C1 | Standard library only, nothing from the internet | decided | constraints.md C1; D1 | review |"
        self.assert_row_fails([*REQUIREMENT_ROWS, duplicate], 7, "duplicate id")

    def test_a_bad_id_fails(self) -> None:
        self.assert_row_fails(rows_with(6, data_row().replace("RQ-DATA-01", "RQ-XYZ-01")), 6, "RQ-XYZ-01")

    def test_an_empty_status_fails(self) -> None:
        self.assert_row_fails(rows_with(6, data_row(status="")), 6, "Status is empty")

    def test_an_empty_verified_by_fails(self) -> None:
        self.assert_row_fails(rows_with(6, data_row(verified="")), 6, "Verified by is empty")

    def test_a_row_with_four_cells_fails(self) -> None:
        row = "| RQ-DATA-01 | The page shows one reading from the firmware | decided | D2 |"
        self.assert_row_fails(rows_with(6, row), 6, "4 cells")

    def test_a_retired_row_with_a_digit_passes(self) -> None:
        row = "| NG2 | Moved to 2 places | retired | objectives.md non-goals | review |"
        self.assertEqual(self.check({REQ_DOC: requirement_file(rows_with(5, row))}), [])

    def test_notes_in_parentheses_are_ignored(self) -> None:
        row = (
            "| C2 | Pointer: constraints.md C2 | built | constraints.md C2 "
            "| ScriptRunTests.test_help_states_the_rules (note: 3 cases) |"
        )
        self.assertEqual(self.check({REQ_DOC: requirement_file(rows_with(1, row))}), [])

    def test_two_area_tables_are_both_read(self) -> None:
        second = "\n## Data\n| Id | Statement or pointer | Status | Source | Verified by |\n|---|---|---|---|---|\n"
        good = "| RQ-DATA-02 | The page shows one reading | decided | D2 | review |\n"
        bad = "| RQ-DATA-02 | The page shows one reading | decided | D2 | NoSuchTest.test_page |\n"
        self.assertEqual(self.check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, second + good)}), [])
        found = self.run_check({REQ_DOC: requirement_file(REQUIREMENT_ROWS, second + bad)})
        self.assertEqual(codes(found), [(REQ_DOC, 17, "I")])

    def test_a_table_header_that_differs_fails(self) -> None:
        text = requirement_file(REQUIREMENT_ROWS).replace("| Id | Statement or pointer |", "| Id | Statement |", 1)
        self.assertEqual(codes(self.run_check({REQ_DOC: text})), [(REQ_DOC, 4, "I")])

    def test_a_required_header_without_a_separator_fails(self) -> None:
        text = requirement_file(REQUIREMENT_ROWS).replace("|---|---|---|---|---|\n", "", 1)
        found = self.run_check({REQ_DOC: text})
        self.assertIn((REQ_DOC, 4, "I"), codes(found))
        self.assertTrue(any("not followed by a separator line" in item[3] for item in found))
        # With no separator the header and every row are outside a table, so each of their lines is a finding too.
        self.assertEqual(set(codes(found)), {(REQ_DOC, line, "I") for line in range(4, 12)})


class DecisionRecordTests(FixtureCase):
    """Rule J through check_root: decision headings count up from D1 across decisions.md and decisions-2.md, and a Status
    line is the last non-blank line of its record and reads in one of the three forms."""

    base = REQUIREMENT_BASE

    def test_a_good_pair_passes(self) -> None:
        self.assertEqual(self.check(), [])

    def test_a_duplicate_decision_number_fails(self) -> None:
        text = "# Decisions 2\n\n## D2. Again\n\nText.\n"
        self.assertEqual(self.check({DECISION_2_DOC: text}), [(DECISION_2_DOC, 3, "J")])

    def test_an_out_of_order_decision_number_fails(self) -> None:
        text = "# Decisions\n\n## D1. First\n\nText.\n\n## D3. Third\n\nText.\n\n## D2. Second\n\nText.\n"
        index = REQUIREMENT_INDEX.replace("| [decisions 2](decisions-2.md) | Why |\n", "")
        changes = {DECISION_DOC: text, DECISION_2_DOC: None, INDEX: index}
        self.assertEqual(self.check(changes), [(DECISION_DOC, 7, "J"), (DECISION_DOC, 11, "J")])

    def test_a_gap_in_the_decision_numbers_fails(self) -> None:
        text = "# Decisions 2\n\n## D4. Skipped\n\nText.\n"
        self.assertEqual(self.check({DECISION_2_DOC: text}), [(DECISION_2_DOC, 3, "J")])

    def test_a_status_line_that_is_not_last_fails(self) -> None:
        text = "# Decisions 2\n\n## D3. A later decision\n\nStatus: built\n\nText after.\n"
        self.assertEqual(self.check({DECISION_2_DOC: text}), [(DECISION_2_DOC, 5, "J")])

    def test_an_unknown_status_form_fails(self) -> None:
        text = "# Decisions 2\n\n## D3. A later decision\n\nText.\nStatus: done\n"
        self.assertEqual(self.check({DECISION_2_DOC: text}), [(DECISION_2_DOC, 6, "J")])

    def test_superseded_by_a_missing_decision_fails(self) -> None:
        text = "# Decisions 2\n\n## D3. A later decision\n\nText.\nStatus: superseded by D99\n"
        self.assertEqual(self.check({DECISION_2_DOC: text}), [(DECISION_2_DOC, 6, "J")])

    def test_superseded_by_an_existing_decision_passes(self) -> None:
        text = "# Decisions 2\n\n## D3. A later decision\n\nText.\nStatus: superseded by D1\n"
        self.assertEqual(self.check({DECISION_2_DOC: text}), [])

    def test_an_unresolved_decision_ref_in_a_requirement_source_fails(self) -> None:
        found = self.run_check({REQ_DOC: requirement_file(rows_with(6, data_row(source="D99; C1")))})
        self.assertEqual(set(codes(found)), {(REQ_DOC, 12, "I")})
        self.assertTrue(any("D99" in item[3] for item in found))

    def test_a_malformed_heading_with_a_number_counts_in_the_sequence(self) -> None:
        text = "# Decisions 2\n\n## D3 Third\n\nText.\n\n## D4. Fourth\n\nText.\n"
        self.assertEqual(self.check({DECISION_2_DOC: text}), [(DECISION_2_DOC, 3, "J")])
        text = "# Decisions 2\n\n## D35 Title\n\nText.\n\n## D36. Next\n\nText.\n"
        self.assertEqual(self.check({DECISION_2_DOC: text}), [(DECISION_2_DOC, 3, "J")])

    def test_a_malformed_decision_heading_fails_and_its_status_is_still_read(self) -> None:
        for heading in ("D35 Title", "D35.Title", "D0. Zero", "D035. Title"):
            with self.subTest(heading=heading):
                text = f"# Decisions 2\n\n## {heading}\n\nText.\n"
                found = self.run_check({DECISION_2_DOC: text})
                self.assertEqual(codes(found), [(DECISION_2_DOC, 3, "J")])
                self.assertIn("not a decision heading of the form ## D<n>. <title>", found[0][3])
        text = "# Decisions 2\n\n## D35 Title\n\nText.\nStatus: done\n"
        self.assertEqual(self.check({DECISION_2_DOC: text}), [(DECISION_2_DOC, 3, "J"), (DECISION_2_DOC, 6, "J")])

    def test_a_line_that_only_looks_like_a_status_line_fails(self) -> None:
        for line in ("status: done", "  Status: built"):
            with self.subTest(line=line):
                text = f"# Decisions 2\n\n## D3. A later decision\n\nText.\n{line}\n"
                found = self.run_check({DECISION_2_DOC: text})
                self.assertEqual(codes(found), [(DECISION_2_DOC, 6, "J")])
                self.assertIn("Status line must start the line as Status:", found[0][3])


class RequirementDiffTests(FixtureCase):
    """Rule K through check_root with a fake git runner. The base copies are the good table and an empty history."""

    base = REQUIREMENT_BASE
    copies: Mapping[str, str] = {REQ_DOC: REQUIREMENT_GOOD, HISTORY_DOC: "# Requirement history\n"}

    def diff(
        self,
        changes: Mapping[str, str | None] | None = None,
        copies: Mapping[str, str] | None = None,
        ref: str | None = "main",
        calls: list[list[str]] | None = None,
        rev_code: int = 0,
        error: BaseException | None = None,
        ls_code: int = 0,
    ) -> tuple[list[hc.Finding], list[str]]:
        self.build(changes)
        notes: list[str] = []
        run = git_fake(
            self.copies if copies is None else copies, rev_code=rev_code, calls=calls, error=error, ls_code=ls_code
        )
        return hc.check_root(self.root, base_ref=ref, run=run, notes=notes), notes

    def test_a_changed_statement_without_a_dated_entry_fails(self) -> None:
        found, _ = self.diff({REQ_DOC: requirement_file(rows_with(6, data_row(statement=THERMAL_STATEMENT)))})
        self.assertEqual(codes(found), [(REQ_DOC, 12, "K")])
        self.assertIn("RQ-DATA-01", found[0][3])

    def test_a_changed_statement_with_a_dated_entry_passes(self) -> None:
        history = (
            "# Requirement history\n\n## RQ-DATA-01 The page shows one reading\n"
            "- 2026-12-13, D2, issue #7. The reading source changed.\n"
        )
        found, _ = self.diff({REQ_DOC: requirement_file(rows_with(6, data_row(statement=THERMAL_STATEMENT))), HISTORY_DOC: history})
        self.assertEqual(found, [])

    def test_an_entry_already_in_the_base_does_not_cover_a_new_change(self) -> None:
        history = "# Requirement history\n\n## RQ-DATA-01 The page shows one reading\n- 2026-12-01, D2, issue #7. First.\n"
        changed = requirement_file(rows_with(6, data_row(statement=THERMAL_STATEMENT)))
        found, _ = self.diff({REQ_DOC: changed, HISTORY_DOC: history}, copies={REQ_DOC: REQUIREMENT_GOOD, HISTORY_DOC: history})
        self.assertEqual(codes(found), [(REQ_DOC, 12, "K")])

    def test_a_changed_pointer_cell_without_a_dated_entry_fails(self) -> None:
        row = "| C2 | Pointer: constraints.md C3 | built | constraints.md C2 | ScriptRunTests.test_help_states_the_rules |"
        found, _ = self.diff({REQ_DOC: requirement_file(rows_with(1, row))})
        self.assertEqual(codes(found), [(REQ_DOC, 7, "K")])

    def test_a_row_that_becomes_superseded_or_retired_without_a_dated_entry_fails(self) -> None:
        for status in ("superseded", "superseded by NG1", "retired"):
            with self.subTest(status=status):
                row = data_row(status=status, verified="review")
                found, _ = self.diff({REQ_DOC: requirement_file(rows_with(6, row))})
                self.assertEqual(codes(found), [(REQ_DOC, 12, "K")])

    def test_a_move_to_built_alone_passes(self) -> None:
        row = data_row(status="built", verified="HttpRoutesTest.test_page_is_served; review")
        found, _ = self.diff({REQ_DOC: requirement_file(rows_with(6, row))})
        self.assertEqual(found, [])

    def test_a_removed_id_fails(self) -> None:
        rows = REQUIREMENT_ROWS[:5] + REQUIREMENT_ROWS[6:]
        found, _ = self.diff({REQ_DOC: requirement_file(rows)})
        self.assertEqual(codes(found), [(REQ_DOC, 1, "K")])
        self.assertIn("NG2 is missing", found[0][3])

    def test_a_new_id_passes(self) -> None:
        row = "| RQ-OPS-01 | Changes are specified first | decided | D2 | review |"
        found, _ = self.diff({REQ_DOC: requirement_file([*REQUIREMENT_ROWS, row])})
        self.assertEqual(found, [])

    def test_a_bullet_in_another_date_format_does_not_count(self) -> None:
        history = "# Requirement history\n\n## RQ-DATA-01 The page shows one reading\n- 2026/12/13, D2, issue #7. Changed.\n"
        found, _ = self.diff({REQ_DOC: requirement_file(rows_with(6, data_row(statement=THERMAL_STATEMENT))), HISTORY_DOC: history})
        self.assertEqual(codes(found), [(REQ_DOC, 12, "K")])

    def test_a_missing_base_copy_passes_with_its_note(self) -> None:
        found, notes = self.diff({REQ_DOC: requirement_file(rows_with(6, data_row(statement=THERMAL_STATEMENT)))}, copies={})
        self.assertEqual(found, [])
        self.assertIn("note: base comparison: origin/main has no requirements.md, every id is new", notes)

    def test_a_base_ref_that_git_cannot_find_is_a_finding(self) -> None:
        found, _ = self.diff(rev_code=1)
        self.assertEqual(codes(found), [(REQ_DOC, 1, "K")])
        self.assertIn("the branch name may be wrong", found[0][3])
        self.assertIn("the checkout needs fetch-depth: 0", found[0][3])

    def test_an_invalid_ref_is_a_finding_and_git_is_not_run(self) -> None:
        calls: list[list[str]] = []
        found, _ = self.diff(ref="-main", calls=calls)
        self.assertEqual(codes(found), [(REQ_DOC, 1, "K")])
        self.assertEqual(calls, [])

    def test_no_base_ref_prints_the_skip_note(self) -> None:
        self.build()
        notes: list[str] = []
        self.assertEqual(hc.check_root(self.root, notes=notes), [])
        self.assertIn(NOTE_SKIPPED, notes)

    def test_a_comparison_prints_how_many_ids_it_compared(self) -> None:
        found, notes = self.diff()
        self.assertEqual(found, [])
        self.assertIn("note: base comparison against origin/main: 7 ids compared", notes)

    def test_a_deleted_requirement_table_removes_every_base_id(self) -> None:
        found, notes = self.diff({REQ_DOC: None})
        base_ids = ("C1", "C2", "C4", "G1", "NG1", "NG2", "RQ-DATA-01")
        self.assertEqual(sorted(codes(found)), sorted([(REQ_DOC, 1, "K")] * len(base_ids)))
        for row_id in base_ids:
            self.assertTrue(any(item[3].startswith(f"{row_id} is missing") for item in found), row_id)
        self.assertIn("note: base comparison against origin/main: 7 ids compared", notes)
        self.assertFalse(any("requirement checks skipped" in line for line in notes), notes)

    def test_a_deleted_requirement_table_with_no_base_table_passes_with_the_note(self) -> None:
        found, notes = self.diff({REQ_DOC: None}, copies={})
        self.assertEqual(found, [])
        self.assertIn("note: requirement checks skipped: harness/architecture/requirements.md is absent", notes)
        self.assertFalse(any("base comparison" in line for line in notes), notes)

    def test_a_failed_ls_tree_is_a_finding_and_never_every_id_is_new(self) -> None:
        changed = {REQ_DOC: requirement_file(rows_with(6, data_row(statement=THERMAL_STATEMENT)))}
        found, notes = self.diff(changed, ls_code=128)
        self.assertEqual(codes(found), [(REQ_DOC, 1, "K")])
        self.assertIn("could not list origin/main", found[0][3])
        self.assertFalse(any("every id is new" in line for line in notes), notes)

    def test_the_base_is_listed_with_ls_tree_and_never_probed_with_cat_file(self) -> None:
        calls: list[list[str]] = []
        self.diff(calls=calls)
        self.assertIn(["ls-tree", "--name-only", "origin/main", "--", REQ_DOC], calls)
        self.assertFalse(any(call[0] == "cat-file" for call in calls), calls)

    def test_a_git_timeout_is_a_finding(self) -> None:
        found, _ = self.diff(error=subprocess.TimeoutExpired(["git"], 30))
        self.assertEqual(codes(found), [(REQ_DOC, 1, "K")])
        self.assertIn("timed out", found[0][3])

    def test_the_comparison_is_a_pure_function_of_the_texts(self) -> None:
        changed = requirement_file(rows_with(6, data_row(statement=THERMAL_STATEMENT)))
        self.assertEqual(codes(hc.rule_k(changed, REQUIREMENT_GOOD, None, None)), [(REQ_DOC, 12, "K")])
        self.assertEqual(hc.rule_k(changed, None, None, None), [])

    def test_run_git_starts_git_with_an_argument_list_no_shell_and_a_timeout(self) -> None:
        done = subprocess.CompletedProcess([], 0, "out", "")
        with mock.patch("subprocess.run", return_value=done) as run:
            result = hc.run_git(["show", "origin/main:x"], self.root)
        self.assertEqual(result, (0, "out"))
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["git", "show", "origin/main:x"])
        self.assertIs(kwargs.get("shell", False), False)
        self.assertEqual((kwargs["cwd"], kwargs["timeout"]), (self.root, hc.GIT_TIMEOUT))

    def test_a_base_ref_with_two_dots_is_refused(self) -> None:
        for ref in ("a..b", "main..x"):
            with self.subTest(ref=ref):
                self.assertIsNotNone(hc.ref_problem(ref))
        self.assertIsNone(hc.ref_problem("release/1.2"))


class MissingFileTests(FixtureCase):
    """A missing requirement table, history file or decisions-2.md: the reason is a note, and the check passes."""

    base = REQUIREMENT_BASE

    def test_an_absent_requirement_table_prints_the_reason_and_passes(self) -> None:
        self.build({REQ_DOC: None})
        notes: list[str] = []
        self.assertEqual(hc.check_root(self.root, notes=notes), [])
        self.assertIn("note: requirement checks skipped: harness/architecture/requirements.md is absent", notes)

    def test_main_exits_0_with_empty_stdout_and_the_reason_on_stderr(self) -> None:
        self.build({REQ_DOC: None})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = hc.main(["--root", str(self.root)], environ={})
        self.assertEqual((code, out.getvalue()), (0, ""))
        self.assertIn("note: requirement checks skipped", err.getvalue())

    def test_an_absent_history_file_counts_as_no_entries(self) -> None:
        self.build({REQ_DOC: requirement_file(rows_with(6, data_row(statement=THERMAL_STATEMENT))), HISTORY_DOC: None})
        found = hc.check_root(self.root, base_ref="main", run=git_fake({REQ_DOC: REQUIREMENT_GOOD}))
        self.assertEqual(codes(found), [(REQ_DOC, 12, "K")])

    def test_an_absent_decisions_2_reads_only_decisions_md(self) -> None:
        index = REQUIREMENT_INDEX.replace("| [decisions 2](decisions-2.md) | Why |\n", "")
        self.assertEqual(self.check({INDEX: index, DECISION_2_DOC: None}), [])
        found = self.run_check(
            {INDEX: index, DECISION_2_DOC: None, REQ_DOC: requirement_file(rows_with(6, data_row(source="D3; C1")))}
        )
        self.assertEqual(set(codes(found)), {(REQ_DOC, 12, "I")})


class CellSplitTests(unittest.TestCase):
    """table_cells: a bar preceded by a backslash stays in its cell, as GitHub reads it. The non-goal ids read the same
    split."""

    def test_an_escaped_bar_does_not_split_a_cell(self) -> None:
        self.assertEqual(hc.table_cells("| a \\| b | c |"), ["a \\| b", "c"])

    def test_bare_bars_split_and_the_end_bars_go(self) -> None:
        self.assertEqual(hc.table_cells("| a | b |"), ["a", "b"])

    def test_a_row_ending_in_an_escaped_bar_keeps_that_bar_in_its_last_cell(self) -> None:
        self.assertEqual(hc.table_cells("| a | b \\|"), ["a", "b \\|"])

    def test_a_non_goal_with_an_escaped_bar_is_read_as_one_home(self) -> None:
        text = "## Non-goals, and why\n| Not a goal | Why | Id |\n|---|---|---|\n| a \\| b | x | NG1 |\n"
        self.assertEqual(hc.non_goal_homes(text), {"NG1": "a \\| b"})


class VerifiedByTests(unittest.TestCase):
    """Rule I's Verified by cell as plain text: a `;` splits only outside parentheses, a note in parentheses is not read,
    and parentheses that do not balance are a finding."""

    def reasons(self, verified: str, status: str = "decided") -> list[str]:
        return hc.verified_reasons(status, verified, frozenset({"C1"}), frozenset(), frozenset({"ReplayTest"}))

    def test_a_semicolon_inside_a_note_does_not_split_the_cell(self) -> None:
        self.assertEqual(self.reasons("ReplayTest (note: a; b)"), [])

    def test_nested_notes_are_removed(self) -> None:
        self.assertEqual(self.reasons("ReplayTest (note (a) and (b))"), [])

    def test_an_entry_that_is_none_of_the_kinds_is_quoted_raw(self) -> None:
        self.assertIn(r"Verified by entry `review \| ok` is none of the five kinds", self.reasons(r"review \| ok"))

    def test_unbalanced_parentheses_are_a_finding(self) -> None:
        for verified in ("ReplayTest (note", "ReplayTest (note))"):
            with self.subTest(verified=verified):
                self.assertEqual(self.reasons(verified), ["Verified by has parentheses that do not balance"])


class DatedBulletTests(unittest.TestCase):
    """Rule K's dated bullets: a top-level `- ` item that starts with a real ISO date, followed by the end of the line, a
    space, a comma or a full stop. Nested items and other date forms do not count."""

    def count(self, line: str) -> int:
        return hc.dated_entries(f"## RQ-DATA-01 The page shows one reading\n{line}\n").get("RQ-DATA-01", 0)

    def test_a_real_date_then_a_boundary_counts(self) -> None:
        for line in ("- 2026-12-13, D33.", "- 2026-12-13 Changed.", "- 2026-12-13.", "- 2026-12-13"):
            with self.subTest(line=line):
                self.assertEqual(self.count(line), 1)

    def test_an_impossible_or_longer_date_does_not_count(self) -> None:
        for line in ("- 2026-13-45", "- 2026-12-130", "- 2026-12-13x", "- 2026-02-29", "- 2026/12/13, D2."):
            with self.subTest(line=line):
                self.assertEqual(self.count(line), 0)

    def test_a_nested_bullet_does_not_count(self) -> None:
        self.assertEqual(self.count("  - 2026-12-13, D2."), 0)

    def test_a_bullet_inside_a_fenced_block_does_not_count(self) -> None:
        text = (
            "# Requirement history\n\n## RQ-DATA-01 The page shows one reading\n"
            "```\n- 2026-12-13, D2.\n```\n- 2026-12-14, D3.\n"
        )
        self.assertEqual(hc.dated_entries(text), {"RQ-DATA-01": 1})


class CommandLineTests(FixtureCase):
    """Exit 0 with no output; exit 1 with one line per finding: file, line, rule letter and reason."""

    def run_main(self, argv: Sequence[str]) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = hc.main(argv, environ={})
        return code, out.getvalue()

    def test_a_clean_tree_exits_0_with_no_output(self) -> None:
        self.build()
        self.assertEqual(self.run_main(["--root", str(self.root)]), (0, ""))

    def test_an_ambient_github_base_ref_is_not_read_when_the_environment_is_given(self) -> None:
        self.build()
        with mock.patch.dict("os.environ", {"GITHUB_BASE_REF": "main"}), mock.patch("subprocess.run") as run:
            result = self.run_main(["--root", str(self.root)])
        self.assertEqual(result, (0, ""))
        run.assert_not_called()

    def test_main_passes_github_base_ref_to_rule_k_and_runs_git_for_origin_main(self) -> None:
        self.build()
        out = io.StringIO()
        failed = subprocess.CompletedProcess([], 1, "", "")
        with contextlib.redirect_stdout(out), mock.patch("subprocess.run", return_value=failed) as run:
            code = hc.main(["--root", str(self.root)], environ={"GITHUB_BASE_REF": "main"})
        expected = ["git", "rev-parse", "--verify", "--quiet", "origin/main^{commit}"]
        self.assertEqual([call.args[0] for call in run.call_args_list], [expected])
        self.assertEqual(code, 1)
        self.assertIn(f"{hc.REQUIREMENTS}:1: K base origin/main not found", out.getvalue())

    def test_a_finding_exits_1_and_prints_one_line(self) -> None:
        self.build({OBJECTIVES: "x\n" * 161})
        self.assertEqual(
            self.run_main(["--root", str(self.root)]),
            (1, f"{OBJECTIVES}:161: A 161 lines, the limit is 160\n"),
        )

    def test_without_github_base_ref_the_skip_note_goes_to_stderr_and_stdout_stays_empty(self) -> None:
        self.build()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = hc.main(["--root", str(self.root)], environ={})
        self.assertEqual((code, out.getvalue()), (0, ""))
        self.assertIn(NOTE_SKIPPED, err.getvalue())


class ConstantsTests(unittest.TestCase):
    """The constants equal the "Line limits" bullet at the end of index.md, which this test reads."""

    def test_the_constants_equal_the_line_limits_bullet(self) -> None:
        index = (ROOT / INDEX).read_bytes().decode("utf-8")
        bullets = [line.strip().lstrip("-").strip() for line in index.split("\n")]
        bullets = [line for line in bullets if line.startswith("Line limits:")]
        self.assertEqual(len(bullets), 1)
        this_page, long_part, others = bullets[0].split(";")
        page_match = re.search(r"this page (\d+)", this_page)
        long_match = re.search(r"(\d+)\s*$", long_part.strip())
        others_match = re.search(r"others (\d+)", others)
        assert page_match is not None and long_match is not None and others_match is not None
        long_names = re.findall(r"`([^`]+)`", long_part)
        self.assertEqual(len(long_names), 6)
        self.assertEqual(int(page_match.group(1)), hc.INDEX_LINE_LIMIT)
        self.assertEqual(int(long_match.group(1)), hc.LONG_LINE_LIMIT)
        self.assertEqual(int(others_match.group(1)), hc.DEFAULT_LINE_LIMIT)
        self.assertEqual({ARCH + name for name in long_names}, set(hc.LONG_DOCUMENTS))


class StandardLibraryTests(unittest.TestCase):
    """The script imports the standard library only, and none of the network or socket modules. Its one process is git,
    for rule K: the name subprocess may be used only inside run_git and git, which an ast test checks. It reads its own
    source."""

    def test_only_standard_library_modules_are_imported(self) -> None:
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        modules: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules.add(node.module.split(".")[0])
        self.assertTrue(modules)
        self.assertEqual(modules - set(sys.stdlib_module_names), set())
        self.assertEqual(modules & {"socket", "urllib", "http", "ssl"}, set())

    def test_subprocess_is_used_only_by_the_git_reader(self) -> None:
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        parents: dict[ast.AST, ast.AST] = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        owners: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id == "subprocess":
                owner: ast.AST = node
                while owner in parents and not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    owner = parents[owner]
                owners.append(owner.name if isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)) else "<module>")
        self.assertIn("run_git", owners)
        self.assertEqual(set(owners) - {"run_git", "git"}, set(), owners)


class RealRepositoryTests(unittest.TestCase):
    """The default root is the project root. This reads no document; CI's Harness check step checks the project."""

    def test_the_default_root_is_the_project_root(self) -> None:
        self.assertEqual(hc.REPO_ROOT, ROOT)


REQUIREMENT_AREAS = (
    "Constraints", "Objectives", "Non-goals", "Protocol", "Limits", "Lag check", "Data", "Dashboard", "Demo", "MCP",
    "Operations",
)
REQUIREMENT_SEED_COUNTS = {"C": 14, "G": 11, "NG": 11, "RQ": 20}
NON_GOAL_IDS = tuple(f"NG{number}" for number in range(1, 12))
HISTORY_TITLE = "# Requirement history"
HISTORY_FORMAT = (
    "Each entry is a `## <id> <title>` heading, then one bullet per change, oldest first, in the form "
    "`- <YYYY-MM-DD>, <decision id>, issue #<n>. <one neutral sentence of reason>.` A long old statement is quoted "
    "verbatim in a sub-list under its bullet."
)
CHANGE_GUIDE = ARCH + "change-guide.md"
POINTER_IDS = re.compile(r"\b(?:NG|C|G)[0-9]+\b")


class LandedRequirementTests(unittest.TestCase):
    """The requirement files of the project, read through the checker's own readers. The table parses, with the 56
    seeded rows; ids are valid and unique; statuses are valid; each statement is its home title or a pointer, and holds
    no digit; each pointer names a home document and its ids; each Verified by entry resolves (kinds a and c) or is
    planned (kind b); each Source decision resolves; the history format holds; objectives.md has the non-goal Id column;
    the five files keep their line limits and name no internal id. No rule is added to the checker. The label of a
    pointer that names no id is a reviewer's check, so no test reads it."""

    requirements: str
    history: str
    objectives: str
    constraints: str
    index: str
    change_guide: str
    rows: list[tuple[int, list[str]]]
    full_rows: list[tuple[int, list[str]]]
    table_problems: list[tuple[int, str]]
    ids: list[str]
    homes: dict[str, str]
    map_names: frozenset[str]
    headings: frozenset[str]
    test_names: frozenset[str]
    decision_ids: frozenset[str]

    @classmethod
    def setUpClass(cls) -> None:
        tree = hc.Tree(ROOT)
        cls.requirements = tree.read(hc.REQUIREMENTS) or ""
        cls.history = tree.read(hc.REQUIREMENT_HISTORY) or ""
        cls.objectives = tree.read(hc.OBJECTIVES) or ""
        cls.constraints = tree.read(hc.CONSTRAINTS) or ""
        cls.index = tree.read(INDEX) or ""
        cls.change_guide = tree.read(CHANGE_GUIDE) or ""
        cls.rows, cls.table_problems = hc.requirement_rows(cls.requirements)
        cls.ids = [cells[0] for _, cells in cls.rows]
        cls.full_rows = [(line, cells) for line, cells in cls.rows if len(cells) == 5]
        cls.homes, cls.map_names, cls.headings, cls.test_names = hc.requirement_facts(
            tree, cls.index, lambda _: None
        )
        cls.decision_ids = frozenset(
            f"D{number}" for name in hc.DECISION_FILES for _, number in hc.decision_headings(tree.read(name) or "")
        )

    def five_files(self) -> list[tuple[str, str]]:
        """The requirement files and the files this change edits: the line limits and internal ids apply to each."""
        return [
            (hc.REQUIREMENTS, self.requirements),
            (hc.REQUIREMENT_HISTORY, self.history),
            (INDEX, self.index),
            (hc.OBJECTIVES, self.objectives),
            (CHANGE_GUIDE, self.change_guide),
        ]

    def home_titles(self, document: str) -> dict[str, str]:
        """The home titles that a pointer may name in one document of the map: constraints.md and objectives.md."""
        if ARCH + document == hc.CONSTRAINTS:
            return hc.constraint_titles(self.constraints)
        if ARCH + document == hc.OBJECTIVES:
            return {**hc.goal_homes(self.objectives), **hc.non_goal_homes(self.objectives)}
        return {}

    @staticmethod
    def entries_of(cell: str) -> list[tuple[str, str]] | None:
        """(kind, value) of each Verified by entry, or None when the parentheses do not balance."""
        parts = hc.split_entries(cell)
        if parts is None:
            return None
        return [hc.verified_entry(part.strip()) for part in parts]

    def test_the_table_parses_and_has_the_seeded_rows_by_area(self) -> None:
        self.assertEqual(self.table_problems, [])
        counts = {kind: [hc.row_kind(row_id) for row_id in self.ids].count(kind) for kind in REQUIREMENT_SEED_COUNTS}
        self.assertEqual(counts, REQUIREMENT_SEED_COUNTS)

    def test_every_row_has_five_cells(self) -> None:
        problems = [
            f"{cells[0] or '(no id)'}: the row at line {line} has {len(cells)} cells, expected 5"
            for line, cells in self.rows
            if len(cells) != 5
        ]
        self.assertEqual(problems, [])

    def test_the_area_tables_follow_the_spec_order(self) -> None:
        titles = [title for _, title in hc.level_two_headings(self.requirements)]
        self.assertEqual(titles[:3], ["Format", "Entry rules", "Change protocol"])
        self.assertEqual([title for title in titles if title in REQUIREMENT_AREAS], list(REQUIREMENT_AREAS))
        headers = [header for _, header, _ in hc.markdown_tables(self.requirements)]
        self.assertEqual(headers, [hc.REQUIREMENT_COLUMNS] * len(REQUIREMENT_AREAS))

    def test_ids_are_valid_and_unique(self) -> None:
        self.assertEqual([row_id for row_id in self.ids if hc.ROW_ID.fullmatch(row_id) is None], [])
        self.assertEqual(sorted({row_id for row_id in self.ids if self.ids.count(row_id) > 1}), [])

    def test_status_values_are_valid(self) -> None:
        ids = frozenset(self.ids)
        problems = [
            f"{cells[0]}: {reason}"
            for _, cells in self.full_rows
            for reason in hc.status_reasons(cells[2], ids)
        ]
        self.assertEqual(problems, [])

    def test_each_statement_is_its_home_title_or_a_pointer_and_holds_no_digit(self) -> None:
        problems = [
            f"{cells[0]}: {reason}"
            for _, cells in self.full_rows
            for reason in hc.statement_reasons(cells[0], cells[1], cells[2], self.homes)
        ]
        self.assertEqual(problems, [])

    def test_each_pointer_names_a_home_document_and_its_ids(self) -> None:
        problems: list[str] = []
        for _, cells in self.full_rows:
            row_id, statement = cells[0], cells[1]
            if not statement.startswith(hc.POINTER):
                continue
            body = statement[len(hc.POINTER) :].strip()
            documents = hc.SOURCE_DOCUMENT.findall(body)
            if not documents:
                problems.append(f"{row_id}: the pointer names no document")
            problems += [
                f"{row_id}: {document} is not in the document map"
                for document in documents
                if document not in self.map_names
            ]
            named: dict[str, str] = {}
            for document in documents:
                named.update(self.home_titles(document))
            pointed = POINTER_IDS.findall(body)
            problems += [
                f"{row_id}: the pointer names {pointed_id}, which has no home title in the document"
                for pointed_id in pointed
                if pointed_id not in named
            ]
            if hc.row_kind(row_id) in ("C", "G", "NG"):
                if row_id not in pointed:
                    problems.append(f"{row_id}: the pointer does not name its own id")
                elif hc.DIGIT.search(self.homes.get(row_id, "")) is None:
                    problems.append(f"{row_id}: the home title has no digit, so the cell must hold the title")
        self.assertEqual(problems, [])

    def test_each_verified_by_entry_resolves_or_is_planned(self) -> None:
        problems: list[str] = []
        for _, cells in self.full_rows:
            row_id, status = cells[0], cells[2]
            entries = self.entries_of(cells[4])
            if entries is None:
                problems.append(f"{row_id}: Verified by has parentheses that do not balance")
                continue
            for kind, value in entries:
                if kind == "a" and value not in self.test_names:
                    problems.append(f"{row_id}: no test or method named {value}")
                elif kind == "c" and value not in self.headings:
                    problems.append(f"{row_id}: no ## heading {value!r} in testing.md")
                elif kind == "b":
                    problems += [f"{row_id}: {reason}" for reason in hc.planned_reasons(value)]
                    if status == "built":
                        problems.append(f"{row_id}: a planned entry on a built row")
                elif kind == "e":
                    problems += [
                        f"{row_id}: {item.strip()} is not the id of a row"
                        for item in value.split(",")
                        if item.strip() not in self.ids
                    ]
                elif kind not in ("a", "c", "d"):
                    problems.append(f"{row_id}: entry {value!r} is none of the five kinds")
        self.assertEqual(problems, [])

    def test_a_built_row_has_a_test_a_by_hand_heading_or_review_and_no_planned_entry(self) -> None:
        problems: list[str] = []
        for _, cells in self.full_rows:
            if cells[2] != "built":
                continue
            kinds = {kind for kind, _ in self.entries_of(cells[4]) or []}
            if not kinds & {"a", "c", "d"}:
                problems.append(f"{cells[0]}: no test, by-hand heading or review")
            if "b" in kinds:
                problems.append(f"{cells[0]}: a planned entry on a built row")
        self.assertEqual(problems, [])

    def test_each_source_decision_resolves(self) -> None:
        problems = [
            f"{cells[0]}: D{int(number)} is no decision heading"
            for _, cells in self.full_rows
            for number in hc.DECISION_REF.findall(cells[3])
            if f"D{int(number)}" not in self.decision_ids
        ]
        self.assertEqual(problems, [])

    def test_the_non_goal_table_has_the_id_column_in_row_order(self) -> None:
        headers = [header for _, header, _ in hc.markdown_tables(self.objectives)]
        self.assertIn(("Not a goal", "Why", "Id"), headers)
        self.assertEqual(list(hc.non_goal_homes(self.objectives)), list(NON_GOAL_IDS))

    def test_the_history_format_holds(self) -> None:
        lines = hc.split_lines(self.history)
        self.assertEqual(lines[:1], [HISTORY_TITLE])
        self.assertIn(HISTORY_FORMAT, lines)
        headings = hc.level_two_headings(self.history)
        problems = [
            f"line {number}: heading {title!r} does not start with a row id"
            for number, title in headings
            if (title.split() or [""])[0] not in self.ids
        ]
        first = min((number for number, _ in headings), default=len(lines) + 1)
        problems += [
            f"line {number}: bullet is not dated"
            for number, line in enumerate(lines, start=1)
            if number > first and line.startswith("- ") and not hc.is_dated_bullet(line)
        ]
        self.assertEqual(problems, [])

    def test_the_files_keep_their_line_limits(self) -> None:
        for rel, text in self.five_files():
            with self.subTest(rel=rel):
                self.assertLessEqual(len(hc.split_lines(text)), hc.line_limit(rel))

    def test_the_files_name_no_internal_id(self) -> None:
        found = [
            f"{rel}:{number}"
            for rel, text in self.five_files()
            for number, line in enumerate(hc.split_lines(text), start=1)
            if hc.ID_PATTERN.search(line) or hc.LOG_WORD_PATTERN.search(line)
        ]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
