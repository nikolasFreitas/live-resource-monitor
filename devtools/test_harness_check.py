"""Tests for devtools/harness_check.py. Standard library only; run with unittest or pytest.

Most rule tests call a rule with plain values: the text, the facts about each path (from listing_of, a fake project
listing made of plain entries) and the heading anchors. The FixtureCase classes (SetTests, TreeTests, CommandLineTests,
EndToEndRuleTests, SpecFormTests, PullRequestTemplateTests, HashedRequirementTests) use small folder trees in a temporary
folder, passed as --root. Two tests read a real file: the line-limit bullet of index.md and the
script's own source (imports). No test runs the check on the project: CI's Harness check step does. No test
uses the network: a link test makes every network call fail. Fixture text holds no ticket id and no decision-log word;
the tests build those from the constants below.
"""

import ast
import contextlib
import io
import re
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
    """A temporary project root. build() writes the base files with the changes applied; None removes a file."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def build(self, changes: Mapping[str, str | None] | None = None) -> None:
        files = dict(BASE_FILES)
        for name, text in (changes or {}).items():
            if text is None:
                files.pop(name, None)
            else:
                files[name] = text
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf-8"))

    def check(self, changes: Mapping[str, str | None] | None = None) -> Codes:
        self.build(changes)
        return codes(hc.check_root(self.root))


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


class CommandLineTests(FixtureCase):
    """Exit 0 with no output; exit 1 with one line per finding: file, line, rule letter and reason."""

    def run_main(self, argv: Sequence[str]) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = hc.main(argv)
        return code, out.getvalue()

    def test_a_clean_tree_exits_0_with_no_output(self) -> None:
        self.build()
        self.assertEqual(self.run_main(["--root", str(self.root)]), (0, ""))

    def test_a_finding_exits_1_and_prints_one_line(self) -> None:
        self.build({OBJECTIVES: "x\n" * 161})
        self.assertEqual(
            self.run_main(["--root", str(self.root)]),
            (1, f"{OBJECTIVES}:161: A 161 lines, the limit is 160\n"),
        )


class ConstantsTests(unittest.TestCase):
    """The constants equal the "Line limits" bullet at the end of index.md. The one test that reads a document."""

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
        self.assertEqual(len(long_names), 5)
        self.assertEqual(int(page_match.group(1)), hc.INDEX_LINE_LIMIT)
        self.assertEqual(int(long_match.group(1)), hc.LONG_LINE_LIMIT)
        self.assertEqual(int(others_match.group(1)), hc.DEFAULT_LINE_LIMIT)
        self.assertEqual({ARCH + name for name in long_names}, set(hc.LONG_DOCUMENTS))


class StandardLibraryTests(unittest.TestCase):
    """The script imports the standard library only, and none of the network or process modules. It reads its own source."""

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
        self.assertEqual(modules & {"socket", "subprocess", "urllib", "http", "ssl"}, set())


class RealRepositoryTests(unittest.TestCase):
    """The default root is the project root. This reads no document; CI's Harness check step checks the project."""

    def test_the_default_root_is_the_project_root(self) -> None:
        self.assertEqual(hc.REPO_ROOT, ROOT)


if __name__ == "__main__":
    unittest.main()
