"""Tests for devtools/repo_guard.py. Standard library only; run with unittest or pytest.

Fixtures use placeholders only (example, EXAMPLE-PC, 192.0.2.10, example@users.noreply.github.com). A user-folder path
is built at run time by user_path(), so this file holds no literal one. Every git call runs in a temporary repository
with a temporary home folder, never in the real repository, and never reads the owner's list.
"""

import argparse
import ast
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from unittest import mock

import repo_guard as guard

DEVTOOLS = Path(__file__).resolve().parent
ROOT = DEVTOOLS.parent
SCRIPT = DEVTOOLS / "repo_guard.py"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
BLOB = "ab" * 20
PLACEHOLDER_MAIL = "example@users.noreply.github.com"
OTHER_MAIL = "person@example.com"
DROPPED = {"GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GITHUB_ACTIONS"}
GitFake = Callable[[Sequence[str]], bytes]


def user_path(*parts: str) -> str:
    """A Windows user-folder path with placeholder parts, built at run time."""
    return "C:" + "\\Users\\" + "\\".join(parts)


def parse(argv: Sequence[str]) -> argparse.Namespace:
    return guard.build_parser().parse_args(list(argv))


def ref_set(existing: set[str]) -> Callable[[str], bool]:
    return lambda ref: ref in existing


def fake_git(existing: set[str]) -> tuple[GitFake, list[list[str]]]:
    """A git stand-in: rev-parse succeeds for the refs in `existing`; other calls return no data. Calls are recorded."""
    calls: list[list[str]] = []

    def run(args: Sequence[str]) -> bytes:
        calls.append(list(args))
        if args[0] == "rev-parse":
            name = args[-1][: -len("^{commit}")]
            if name in existing:
                return b"0" * 40 + b"\n"
            raise guard.GitError("rev-parse")
        return b""

    return run, calls


def scrubbed_env(home: Path) -> dict[str, str]:
    """os.environ without the variables a hook or CI sets, plus git and identity settings for a throwaway repository."""
    empty_config = home / "empty.gitconfig"
    empty_config.write_bytes(b"")
    env = {key: value for key, value in os.environ.items() if key not in DROPPED and not key.startswith("PRE_COMMIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=str(empty_config),
        GIT_AUTHOR_NAME="example",
        GIT_AUTHOR_EMAIL=PLACEHOLDER_MAIL,
        GIT_COMMITTER_NAME="example",
        GIT_COMMITTER_EMAIL=PLACEHOLDER_MAIL,
        USERNAME="example",
        COMPUTERNAME="EXAMPLE-PC",
        USERPROFILE=str(home),
        HOME=str(home),
    )
    return env


def hook_blocks(text: str) -> dict[str, str]:
    """Each hook's lines, keyed by its id. Read as text: no YAML library."""
    blocks: dict[str, str] = {}
    current: str | None = None
    body: list[str] = []
    for line in text.splitlines():
        if line.startswith("      - id: "):
            if current is not None:
                blocks[current] = "\n".join(body)
            current = line.split(": ", 1)[1].strip()
            body = [line]
        elif current is not None and (not line.strip() or line.startswith("        ")):
            body.append(line)
        elif current is not None:
            blocks[current] = "\n".join(body)
            current = None
    if current is not None:
        blocks[current] = "\n".join(body)
    return blocks


class TempHomeCase(unittest.TestCase):
    """A temporary folder with a home folder inside it."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.home.mkdir()


class RuleTests(unittest.TestCase):
    def test_comments_and_blank_lines_match_nothing(self) -> None:
        text = "\n".join(["# secret", "", "   ", "  # other", "\t"])
        self.assertEqual(guard.judge_denylist(text), ([], []))

    def test_a_plain_word_matches_in_any_case(self) -> None:
        patterns, _ = guard.judge_denylist("widget")
        self.assertEqual(guard.line_rules("a WIDGET here", patterns, []), [guard.RULE_LIST])
        self.assertEqual(guard.line_rules("nothing to see", patterns, []), [])

    def test_a_list_line_that_does_not_compile_is_reported_by_number(self) -> None:
        patterns, findings = guard.judge_denylist("ok-word\n(unclosed\nfine")
        self.assertEqual(findings, [(guard.LIST_NAME, 2, guard.RULE_LIST_LINE)])
        self.assertEqual(len(patterns), 2)

    def test_rule2_matches_each_separator_form(self) -> None:
        samples = [
            user_path("example", "notes.txt"),
            "C:" + "\\\\Users\\\\" + "example\\\\notes.txt",
            "C:" + "/Users/" + "example/notes.txt",
        ]
        for text in samples:
            with self.subTest(text=text):
                self.assertEqual(guard.line_rules(text, None, []), [guard.RULE_PATH])

    def test_rule2_also_matches_lower_case_forms(self) -> None:
        samples = [
            "c:" + "\\users\\" + "example\\notes.txt",
            "C:" + "\\USERS\\" + "example\\notes.txt",
            "c:" + "/users/" + "example/notes.txt",
            "c:" + "\\\\users\\\\" + "example\\\\notes.txt",
        ]
        for text in samples:
            with self.subTest(text=text):
                self.assertEqual(guard.line_rules(text, None, []), [guard.RULE_PATH])

    def test_rule2_does_not_match_another_windows_folder(self) -> None:
        self.assertEqual(guard.line_rules("C:" + "\\Windows\\" + "System32", None, []), [])
        self.assertEqual(guard.line_rules("c:" + "\\windows\\" + "system32", None, []), [])

    def test_rule3_matches_whole_words_only(self) -> None:
        names = guard.name_patterns({"USERNAME": "example", "COMPUTERNAME": "EXAMPLE-PC"}, ci=False)
        self.assertEqual(guard.line_rules("the example user", None, names), [guard.RULE_NAME])
        self.assertEqual(guard.line_rules("examples and myexample", None, names), [])

    def test_rule3_computername_matches_as_a_whole_word(self) -> None:
        names = guard.name_patterns({"COMPUTERNAME": "EXAMPLE-PC"}, ci=False)
        self.assertEqual(guard.line_rules("on EXAMPLE-PC today", None, names), [guard.RULE_NAME])
        self.assertEqual(guard.line_rules("on example-pc today", None, names), [guard.RULE_NAME])
        for text in ("xEXAMPLE-PC", "EXAMPLE-PCX", "EXAMPLE-PC2", "my-EXAMPLE-PC2", "myEXAMPLE-PC"):
            with self.subTest(text=text):
                self.assertEqual(guard.line_rules(text, None, names), [])

    def test_rule3_escapes_regex_characters(self) -> None:
        names = guard.name_patterns({"USERNAME": "a.b+c"}, ci=False)
        self.assertEqual(guard.line_rules("x a.b+c y", None, names), [guard.RULE_NAME])
        self.assertEqual(guard.line_rules("x aXbbc y", None, names), [])

    def test_rule3_skips_unset_and_empty_values(self) -> None:
        self.assertEqual(guard.name_patterns({}, ci=False), [])
        self.assertEqual(guard.name_patterns({"USERNAME": "", "COMPUTERNAME": ""}, ci=False), [])

    def test_rule3_is_off_in_ci(self) -> None:
        self.assertEqual(guard.name_patterns({"USERNAME": "example"}, ci=True), [])

    def test_the_repository_address_is_stripped_before_rules_1_and_3(self) -> None:
        names = guard.name_patterns({"USERNAME": "example"}, ci=False)
        address = "https://github.com/example/live-resource-monitor"
        self.assertEqual(guard.line_rules(address, None, names), [])
        patterns, _ = guard.judge_denylist("example")
        self.assertEqual(guard.line_rules(address, patterns, []), [])
        self.assertEqual(guard.line_rules("example " + address, None, names), [guard.RULE_NAME])

    def test_the_repository_address_strip_stops_at_a_longer_repository_name(self) -> None:
        names = guard.name_patterns({"USERNAME": "example"}, ci=False)
        for address in (
            "https://github.com/example/live-resource-monitor",
            "https://github.com/example/live-resource-monitor.git",
            "https://github.com/example/live-resource-monitor/tree/main",
        ):
            with self.subTest(address=address):
                self.assertEqual(guard.line_rules(address, None, names), [])
        mirror = "https://github.com/example/live-resource-monitor-mirror"
        self.assertEqual(guard.strip_repo_address(mirror), mirror)
        self.assertEqual(guard.line_rules(mirror, None, names), [guard.RULE_NAME])

    def test_gitignore_content_is_exempt_from_rule_1_but_not_rule_2(self) -> None:
        patterns, _ = guard.judge_denylist("widget")
        self.assertEqual(guard.blob_findings(".gitignore", BLOB, b"widget\n", patterns, []), [])
        self.assertEqual(
            guard.blob_findings(".gitignore", BLOB, (user_path("example") + "\n").encode(), patterns, []),
            [(".gitignore", 1, guard.RULE_PATH)],
        )
        self.assertEqual(
            guard.blob_findings("notes.txt", BLOB, b"widget\n", patterns, []),
            [("notes.txt", 1, guard.RULE_LIST)],
        )

    def test_the_root_gitignore_name_is_exempt_from_rule_1_but_a_nested_one_is_not(self) -> None:
        patterns, _ = guard.judge_denylist("ignore\ngit")
        self.assertEqual(guard.blob_findings(".gitignore", BLOB, b"clean\n", patterns, []), [])
        withheld = "<path withheld, blob " + BLOB[:12] + ">"
        self.assertEqual(
            guard.blob_findings("sub/.gitignore", BLOB, b"clean\n", patterns, []),
            [(withheld, 0, guard.RULE_FILE_LIST)],
        )

    def test_the_root_gitignore_name_still_gets_rule_3(self) -> None:
        names = guard.name_patterns({"USERNAME": "gitignore"}, ci=False)
        self.assertEqual(
            guard.judge_file(".gitignore", [], [], names, ".gitignore", "<hidden>"),
            [("<hidden>", 0, guard.RULE_FILE_NAME)],
        )

    def test_a_binary_blob_is_skipped(self) -> None:
        data = b"\0" + user_path("example").encode()
        self.assertEqual(guard.blob_findings("font.woff", BLOB, data, [], []), [])

    def test_a_binary_blob_still_has_its_name_judged(self) -> None:
        patterns, _ = guard.judge_denylist("gizmo")
        data = b"\0" + user_path("example").encode()
        found = guard.blob_findings("gizmo.bin", BLOB, data, patterns, [])
        self.assertEqual(found, [("<path withheld, blob " + BLOB[:12] + ">", 0, guard.RULE_FILE_LIST)])

    def test_the_binary_probe_covers_the_first_8000_bytes(self) -> None:
        self.assertTrue(guard.is_binary(b"x" * 7999 + b"\0"))
        self.assertFalse(guard.is_binary(b"x" * 8000 + b"\0"))

    def test_a_listed_file_name_hides_the_path_on_every_finding(self) -> None:
        patterns, _ = guard.judge_denylist("gizmo")
        found = guard.judge_file("gizmo.txt", [(1, user_path("example"))], patterns, [], "gizmo.txt", "<hidden>")
        self.assertEqual(found, [("<hidden>", 0, guard.RULE_FILE_LIST), ("<hidden>", 1, guard.RULE_PATH)])
        clean = guard.judge_file("notes.txt", [(1, "plain")], patterns, [], "notes.txt", "<hidden>")
        self.assertEqual(clean, [])

    def test_a_user_name_in_a_file_name_is_a_finding_with_no_line(self) -> None:
        names = guard.name_patterns({"USERNAME": "example"}, ci=False)
        self.assertEqual(guard.name_rules("example-notes.txt", [], names), [guard.RULE_FILE_NAME])
        self.assertEqual(guard.name_rules("examples.txt", [], names), [])

    def test_added_lines_follow_the_hunk_counts(self) -> None:
        added = "\n".join(
            [
                "diff --git a/notes.txt b/notes.txt",
                "--- /dev/null",
                "+++ b/notes.txt",
                "@@ -0,0 +1,4 @@",
                "++ content",
                "+--x",
                "+plain",
                "+++ not a header",
                "",
            ]
        )
        removed = "\n".join(
            [
                "diff --git a/gone.txt b/gone.txt",
                "--- a/gone.txt",
                "+++ /dev/null",
                "@@ -1,2 +0,0 @@",
                "-a",
                "-b",
                "",
            ]
        )
        last = "\n".join(
            [
                "diff --git a/last.txt b/last.txt",
                "--- a/last.txt",
                "+++ b/last.txt",
                "@@ -2 +2 @@",
                "-old",
                "\\ No newline at end of file",
                "+new",
                "\\ No newline at end of file",
                "",
            ]
        )
        self.assertEqual(
            guard.added_lines(added),
            [(1, "+ content"), (2, "--x"), (3, "plain"), (4, "++ not a header")],
        )
        self.assertEqual(guard.added_lines(removed), [])
        self.assertEqual(guard.added_lines(last), [(2, "new")])

    def test_split_range_needs_two_refs(self) -> None:
        self.assertEqual(guard.split_range("main..HEAD"), ("main", "HEAD"))
        for bad in ("HEAD", "..HEAD", "main..", "a...b", "-x..HEAD", "main..-x"):
            with self.subTest(bad=bad), self.assertRaises(guard.UsageError):
                guard.split_range(bad)

    def test_findings_print_as_written_and_escape_what_is_not_printable(self) -> None:
        line = guard.format_finding(("café.txt", 2, guard.RULE_LIST))
        self.assertEqual(line, "café.txt:2: rule 1: local list entry")
        escape = guard.format_finding(("bad\x1b[31m.txt", 1, guard.RULE_LIST))
        self.assertEqual(escape, "bad\\x1b[31m.txt:1: rule 1: local list entry")
        broken = guard.format_finding(("two\nlines.txt", 1, guard.RULE_LIST))
        self.assertEqual(broken, "two\\nlines.txt:1: rule 1: local list entry")
        self.assertNotIn("\n", broken)
        self.assertEqual(guard.as_printed("\udcff"), "\\udcff")

    def test_a_file_name_finding_has_no_line_number(self) -> None:
        withheld = "<path withheld, blob " + BLOB[:12] + ">"
        self.assertEqual(
            guard.format_finding((withheld, 0, guard.RULE_FILE_NAME)),
            withheld + ": rule 3: file name",
        )


class ListFileTests(TempHomeCase):
    def test_a_missing_list_is_a_warning_only(self) -> None:
        self.assertEqual(guard.read_denylist(self.home), ([], [], [guard.OFF_WARNING]))

    def test_a_list_that_is_not_utf8_is_a_finding_on_line_1(self) -> None:
        (self.home / guard.LIST_NAME).write_bytes(b"\xff\xfe gizmo\n")
        self.assertEqual(guard.read_denylist(self.home), ([], [(guard.LIST_NAME, 1, guard.RULE_LIST_FILE)], []))

    def test_a_readable_list_is_judged_line_by_line(self) -> None:
        (self.home / guard.LIST_NAME).write_bytes(b"gizmo\n(bad\n")
        patterns, findings, notes = guard.read_denylist(self.home)
        self.assertEqual(len(patterns), 1)
        self.assertEqual(findings, [(guard.LIST_NAME, 2, guard.RULE_LIST_LINE)])
        self.assertEqual(notes, [])


class ModeAndRefTests(unittest.TestCase):
    def test_each_mode_flag_selects_its_mode(self) -> None:
        cases = {
            ("--staged",): "staged",
            ("--push",): "push",
            ("--range", "main..HEAD"): "range",
            ("--all-history",): "all-history",
            ("--ci",): "ci",
        }
        for argv, expected in cases.items():
            with self.subTest(argv=argv):
                self.assertEqual(guard.choose_mode(parse(argv), {}), expected)

    def test_no_mode_and_no_ci_is_a_usage_error(self) -> None:
        with self.assertRaises(guard.UsageError):
            guard.choose_mode(parse([]), {})

    def test_two_mode_flags_are_a_usage_error(self) -> None:
        with self.assertRaises(guard.UsageError):
            guard.choose_mode(parse(["--staged", "--push"]), {})
        with self.assertRaises(guard.UsageError):
            guard.choose_mode(parse(["--staged", "--all-history"]), {"GITHUB_ACTIONS": "true"})

    def test_a_bad_range_is_a_usage_error(self) -> None:
        with self.assertRaises(guard.UsageError):
            guard.choose_mode(parse(["--range", "nodots"]), {})

    def test_github_actions_selects_ci_even_with_a_push_flag(self) -> None:
        self.assertEqual(guard.choose_mode(parse(["--push"]), {"GITHUB_ACTIONS": "true"}), "ci")
        self.assertEqual(guard.choose_mode(parse([]), {"GITHUB_ACTIONS": "true"}), "ci")

    def test_an_empty_github_actions_value_is_not_ci(self) -> None:
        with self.assertRaises(guard.UsageError):
            guard.choose_mode(parse([]), {"GITHUB_ACTIONS": ""})

    def test_push_refs_flags_win_over_the_environment(self) -> None:
        env = {"PRE_COMMIT_FROM_REF": "from-env", "PRE_COMMIT_TO_REF": "to-env"}
        self.assertEqual(
            guard.push_refs(parse(["--from-ref", "a", "--to-ref", "b"]), env),
            ("a", "b"),
        )
        self.assertEqual(guard.push_refs(parse(["--push"]), env), ("from-env", "to-env"))
        self.assertEqual(guard.push_refs(parse(["--push"]), {}), (None, None))

    def test_choose_range_uses_both_refs_when_both_exist(self) -> None:
        exists = ref_set({"a", "b", "HEAD", "origin/main"})
        self.assertEqual(guard.choose_range("a", "b", exists), (["a..b"], "b", None))

    def test_choose_range_falls_back_in_order_with_fixed_names(self) -> None:
        cases = [
            ({"@{upstream}", "origin/main", "HEAD"}, ["@{upstream}..HEAD"], "@{upstream}..HEAD"),
            ({"origin/main", "HEAD"}, ["origin/main..HEAD"], "origin/main..HEAD"),
            ({"HEAD"}, ["HEAD"], "all commits"),
        ]
        for existing, expected, name in cases:
            with self.subTest(existing=sorted(existing)):
                self.assertEqual(guard.choose_range(None, None, ref_set(existing)), (expected, "HEAD", name))

    def test_missing_flag_refs_fall_back_and_name_no_ci(self) -> None:
        exists = ref_set({"origin/main", "HEAD"})
        self.assertEqual(
            guard.choose_range("0" * 40, "missing", exists),
            (["origin/main..HEAD"], "HEAD", "origin/main..HEAD"),
        )


class ModeWithFakeGitTests(TempHomeCase):
    def test_staged_mode_never_reads_refs(self) -> None:
        run, calls = fake_git(set())
        guard.run_mode("staged", parse(["--staged"]), env={}, home=self.home, run_git=run)
        self.assertEqual({call[0] for call in calls}, {"diff", "ls-files"})

    def test_push_without_refs_uses_the_fallbacks_in_order(self) -> None:
        cases = [
            ({"@{upstream}", "origin/main", "HEAD"}, "@{upstream}..HEAD"),
            ({"origin/main", "HEAD"}, "origin/main..HEAD"),
            ({"HEAD"}, "HEAD"),
        ]
        for existing, expected in cases:
            with self.subTest(expected=expected):
                run, calls = fake_git(existing)
                guard.run_mode("push", parse(["--push"]), env={}, home=self.home, run_git=run)
                rev_lists = [call for call in calls if call[0] == "rev-list"]
                self.assertEqual(rev_lists[-1][-1], expected)

    def test_missing_refs_never_select_ci(self) -> None:
        run, calls = fake_git({"HEAD"})
        env = {"PRE_COMMIT_FROM_REF": "0" * 40, "PRE_COMMIT_TO_REF": "missing"}
        guard.run_mode("push", parse(["--push"]), env=env, home=self.home, run_git=run)
        self.assertIn(["rev-list", "--parents", "HEAD"], calls)

    def test_ci_reads_the_tree_of_head_and_no_commits(self) -> None:
        run, calls = fake_git(set())
        guard.run_mode("ci", parse(["--ci"]), env={}, home=self.home, run_git=run)
        self.assertIn(["ls-tree", "-r", "-z", "--full-tree", "HEAD"], calls)
        self.assertFalse(any(call[0] == "rev-list" for call in calls))


class RepoCase(TempHomeCase):
    """A temporary repository on branch main, with a placeholder identity and no global git configuration."""

    def setUp(self) -> None:
        super().setUp()
        self.repo = self.home.parent / "repo"
        self.repo.mkdir()
        self.env = scrubbed_env(self.home)
        self.git("init", "-b", "main")

    def git(self, *args: str, stdin: bytes | None = None) -> str:
        done = subprocess.run(
            ["git", *args], cwd=self.repo, env=self.env, input=stdin, capture_output=True, check=True
        )
        return done.stdout.decode("utf-8", "replace").strip()

    def write(self, name: str, data: bytes) -> None:
        target = self.repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def stage(self, name: str, data: bytes) -> None:
        self.write(name, data)
        self.git("add", "--", name)

    def commit(self, message: str, files: Mapping[str, bytes] | None = None) -> str:
        for name, data in (files or {}).items():
            self.stage(name, data)
        self.git("commit", "--allow-empty", "-F", "-", stdin=message.encode("utf-8"))
        return self.git("rev-parse", "HEAD")

    def commit_as(self, author: str, committer: str, message: str, files: Mapping[str, bytes] | None = None) -> str:
        """Like commit, with the author and committer e-mail set through the GIT_* variables of this one git call."""
        for name, data in (files or {}).items():
            self.stage(name, data)
        env = dict(
            self.env,
            GIT_AUTHOR_NAME="example",
            GIT_AUTHOR_EMAIL=author,
            GIT_COMMITTER_NAME="example",
            GIT_COMMITTER_EMAIL=committer,
        )
        subprocess.run(
            ["git", "commit", "--allow-empty", "-F", "-"],
            cwd=self.repo,
            env=env,
            input=message.encode("utf-8"),
            capture_output=True,
            check=True,
        )
        return self.git("rev-parse", "HEAD")

    def write_list(self, text: str) -> None:
        (self.home / guard.LIST_NAME).write_bytes(text.encode("utf-8"))

    def guard(
        self,
        *args: str,
        env: Mapping[str, str] | None = None,
        drop: Sequence[str] = (),
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        run_env = dict(self.env, PYTHONIOENCODING="utf-8")
        for key in drop:
            run_env.pop(key, None)
        run_env.update(env or {})
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=cwd or self.repo,
            env=run_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )


class StagedCliTests(RepoCase):
    def test_a_staged_user_path_fails_and_names_the_rule_only(self) -> None:
        self.stage("notes.txt", b"hello\n" + (user_path("example", "x") + "\n").encode())
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("notes.txt:2: rule 2: absolute user-folder path", result.stdout)
        self.assertNotIn("users", (result.stdout + result.stderr).lower())

    def test_the_index_is_read_not_the_working_tree(self) -> None:
        self.stage("notes.txt", (user_path("example", "x") + "\n").encode())
        self.write("notes.txt", b"clean again\n")
        self.assertEqual(self.guard("--staged").returncode, 1)

    def test_a_clean_index_passes_even_when_the_working_tree_is_dirty(self) -> None:
        self.stage("notes.txt", b"clean\n")
        self.write("notes.txt", (user_path("example", "x") + "\n").encode())
        self.assertEqual(self.guard("--staged").returncode, 0)

    def test_no_list_file_prints_the_warning_and_passes_when_clean(self) -> None:
        self.stage("notes.txt", b"clean\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 0)
        self.assertIn("the owner-specific checks are off", result.stderr)

    def test_no_list_file_still_fails_rule_2(self) -> None:
        self.stage("notes.txt", (user_path("example") + "\n").encode())
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("the owner-specific checks are off", result.stderr)

    def test_a_list_pattern_matches_in_any_case_and_its_text_stays_hidden(self) -> None:
        self.write_list("secret-widget\n")
        self.stage("notes.txt", b"hello\nSecret-Widget here\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("notes.txt:2: rule 1: local list entry", result.stdout)
        self.assertNotIn("widget", (result.stdout + result.stderr).lower())

    def test_comment_and_blank_lines_match_nothing_but_rule_2_still_runs(self) -> None:
        self.write_list("# secret\n\n   \n")
        self.stage("notes.txt", b"secret\n")
        self.assertEqual(self.guard("--staged").returncode, 0)
        self.stage("again.txt", (user_path("example") + "\n").encode())
        self.assertEqual(self.guard("--staged").returncode, 1)

    def test_an_invalid_list_line_fails_without_showing_it(self) -> None:
        self.write_list("good-word\n(unclosed\n")
        self.stage("notes.txt", b"plain\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{guard.LIST_NAME}:2: rule 1: list line does not compile", result.stdout)
        self.assertNotIn("unclosed", (result.stdout + result.stderr).lower())

    def test_a_placeholder_account_name_is_a_whole_word_finding(self) -> None:
        self.stage("notes.txt", b"the example user\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("notes.txt:1: rule 3: account or PC name", result.stdout)
        self.assertNotIn("example", (result.stdout + result.stderr).lower())

    def test_a_placeholder_pc_name_is_a_whole_word_finding(self) -> None:
        self.stage("notes.txt", b"on EXAMPLE-PC today\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("notes.txt:1: rule 3: account or PC name", result.stdout)
        self.assertNotIn("example-pc", (result.stdout + result.stderr).lower())

    def test_an_unset_account_name_is_skipped(self) -> None:
        self.stage("notes.txt", b"the example user\n")
        self.assertEqual(self.guard("--staged", drop=("USERNAME", "COMPUTERNAME")).returncode, 0)

    def test_the_account_name_in_the_repository_address_is_not_reported(self) -> None:
        self.stage("link.txt", b"https://github.com/example/live-resource-monitor\n")
        self.assertEqual(self.guard("--staged").returncode, 0)
        self.stage("other.txt", b"the example user\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("other.txt:1: rule 3", result.stdout)
        self.assertNotIn("link.txt", result.stdout)

    def test_a_listed_word_in_a_file_name_is_withheld(self) -> None:
        self.write_list("gizmo\n")
        self.stage("gizmo-plans.txt", b"clean\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stdout, r"(?m)^<path withheld, blob [0-9a-f]{12}>: rule 1: file name$")
        self.assertNotIn("gizmo", (result.stdout + result.stderr).lower())

    def test_a_listed_word_in_a_file_name_with_a_user_path_in_the_content(self) -> None:
        self.write_list("gizmo\n")
        self.stage("gizmo-plans.txt", (user_path("example") + "\n").encode())
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        line_finding = r"(?m)^<path withheld, blob [0-9a-f]{12}>:1: rule 2: absolute user-folder path$"
        self.assertRegex(result.stdout, line_finding)
        self.assertIn("rule 1: file name", result.stdout)
        text = (result.stdout + result.stderr).lower()
        self.assertNotIn("gizmo", text)
        self.assertNotIn("users", text)

    def test_a_user_name_in_a_file_name_is_withheld(self) -> None:
        self.stage("example-plans.txt", b"clean\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("rule 3: file name", result.stdout)
        self.assertNotIn("example", (result.stdout + result.stderr).lower())

    def test_the_root_gitignore_passes_even_with_list_words_in_its_name(self) -> None:
        self.write_list("ignore\ngit\n")
        self.stage(".gitignore", b"*.pyc\n")
        self.assertEqual(self.guard("--staged").returncode, 0)

    def test_a_nested_gitignore_name_is_still_judged(self) -> None:
        self.write_list("ignore\n")
        self.stage("sub/.gitignore", b"clean\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stdout, r"(?m)^<path withheld, blob [0-9a-f]{12}>: rule 1: file name$")
        self.assertNotIn("ignore", (result.stdout + result.stderr).lower())
        self.assertNotIn("sub/", result.stdout)

    def test_a_staged_deleted_file_is_skipped(self) -> None:
        self.commit("first", {"gone.txt": (user_path("example") + "\n").encode()})
        self.git("rm", "-q", "gone.txt")
        self.assertEqual(self.guard("--staged").returncode, 0)

    def test_a_submodule_pointer_is_not_read_as_a_blob(self) -> None:
        self.git("update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",vendor-lib")
        self.assertEqual(self.guard("--staged").returncode, 0)
        self.commit("pointer")
        self.assertEqual(self.guard("--ci").returncode, 0)

    def test_output_never_contains_the_matched_text(self) -> None:
        self.write_list("secret-widget\n")
        self.stage("notes.txt", ("secret-widget " + user_path("example", "x") + "\n").encode())
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        text = (result.stdout + result.stderr).lower()
        for hidden in ("secret-widget", "widget", "example", "users"):
            self.assertNotIn(hidden, text)


class HistoryCliTests(RepoCase):
    def unrelated_base(self) -> str:
        """A root commit with no tree of its own, not reachable from HEAD: `--range` lists everything above it."""
        return self.git("commit-tree", EMPTY_TREE, "-m", "unrelated base")

    def test_a_root_commit_in_range_is_compared_with_the_empty_tree(self) -> None:
        base = self.unrelated_base()
        root = self.commit("root", {"notes.txt": (user_path("example") + "\n").encode()})
        self.commit("second", {"other.txt": b"clean\n"})
        result = self.guard("--range", f"{base}..HEAD")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{root[:12]} notes.txt:1: rule 2", result.stdout)

    def test_a_clean_root_commit_in_range_passes(self) -> None:
        base = self.unrelated_base()
        self.commit("root", {"notes.txt": b"clean\n"})
        self.commit("second", {"other.txt": b"clean\n"})
        self.assertEqual(self.guard("--range", f"{base}..HEAD").returncode, 0)

    def test_a_root_commit_message_in_range_is_checked(self) -> None:
        base = self.unrelated_base()
        root = self.commit("root note " + user_path("example"), {"notes.txt": b"clean\n"})
        result = self.guard("--range", f"{base}..HEAD")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{root[:12]}:1: rule 2", result.stdout)

    def test_range_checks_the_message_of_each_listed_commit(self) -> None:
        first = self.commit("first", {"notes.txt": b"clean\n"})
        second = self.commit("second " + user_path("example", "x"))
        result = self.guard("--range", f"{first}..HEAD")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{second[:12]}:1: rule 2", result.stdout)

    def test_range_checks_the_added_lines_of_each_listed_commit(self) -> None:
        first = self.commit("first", {"notes.txt": b"clean\n"})
        second = self.commit("second", {"other.txt": (user_path("example") + "\n").encode()})
        result = self.guard("--range", f"{first}..HEAD")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{second[:12]} other.txt:1: rule 2", result.stdout)

    def test_range_withholds_a_listed_file_name_with_the_commit_hash(self) -> None:
        self.write_list("gizmo\n")
        first = self.commit("first", {"notes.txt": b"clean\n"})
        second = self.commit("second", {"gizmo.txt": (user_path("example") + "\n").encode()})
        result = self.guard("--range", f"{first}..HEAD")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{second[:12]} <path withheld>:1: rule 2", result.stdout)
        self.assertIn(f"{second[:12]} <path withheld>: rule 1: file name", result.stdout)
        text = (result.stdout + result.stderr).lower()
        self.assertNotIn("gizmo", text)
        self.assertNotIn("users", text)

    def test_all_history_finds_a_root_commit(self) -> None:
        root = self.commit("root", {"notes.txt": (user_path("example") + "\n").encode()})
        self.commit("second", {"other.txt": b"clean\n"})
        result = self.guard("--all-history")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{root[:12]} notes.txt:1: rule 2", result.stdout)

    def test_all_history_passes_a_clean_repository(self) -> None:
        self.commit("root", {"notes.txt": b"clean\n"})
        self.commit("second", {"other.txt": b"clean\n"})
        self.assertEqual(self.guard("--all-history").returncode, 0)

    def test_a_text_file_marked_minus_diff_is_read_in_range(self) -> None:
        first = self.commit("first", {"notes.txt": b"clean\n"})
        attributes = {".gitattributes": b"*.dat -diff\n", "data.dat": (user_path("example") + "\n").encode()}
        second = self.commit("second", attributes)
        result = self.guard("--range", f"{first}..HEAD")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{second[:12]} data.dat:1: rule 2", result.stdout)

    def test_a_text_file_marked_minus_diff_is_read_in_all_history(self) -> None:
        attributes = {".gitattributes": b"*.dat -diff\n", "data.dat": (user_path("example") + "\n").encode()}
        root = self.commit("root", attributes)
        self.commit("second", {"other.txt": b"clean\n"})
        result = self.guard("--all-history")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{root[:12]} data.dat:1: rule 2", result.stdout)

    def test_a_binary_blob_marked_minus_diff_is_still_skipped(self) -> None:
        first = self.commit("first", {"notes.txt": b"clean\n"})
        binary = b"\0\x01" + (user_path("example") + "\n").encode()
        self.commit("second", {".gitattributes": b"*.dat -diff\n", "data.dat": binary})
        result = self.guard("--range", f"{first}..HEAD")
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("data.dat", result.stdout)

    def test_a_root_file_in_range_is_scanned_from_a_subfolder(self) -> None:
        first = self.commit("first", {"notes.txt": b"clean\n"})
        second = self.commit("second", {"other.txt": (user_path("example") + "\n").encode()})
        (self.repo / "sub").mkdir()
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--range", f"{first}..HEAD"],
            cwd=self.repo / "sub",
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{second[:12]} other.txt:1: rule 2", result.stdout)

    def test_push_uses_origin_main_when_there_is_no_upstream(self) -> None:
        first = self.commit("first " + user_path("example"), {"notes.txt": b"clean\n"})
        self.git("update-ref", "refs/remotes/origin/main", first)
        self.commit("second", {"other.txt": b"clean\n"})
        passed = self.guard("--push")
        self.assertEqual(passed.returncode, 0)
        self.assertIn("listed origin/main..HEAD", passed.stderr)
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        result = self.guard("--push")
        self.assertEqual(result.returncode, 1)
        self.assertIn("listed all commits", result.stderr)
        self.assertIn(f"{first[:12]}:1: rule 2", result.stdout)

    def test_a_branch_name_with_a_list_word_is_never_printed(self) -> None:
        self.write_list("gizmo\n")
        first = self.commit("first", {"notes.txt": b"clean\n"})
        second = self.commit("second", {"other.txt": b"clean\n"})
        self.git("branch", "gizmo-branch", second)
        cases = [
            ["--range", f"{first}..gizmo-branch"],
            ["--push", "--from-ref", first, "--to-ref", "gizmo-branch"],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                result = self.guard(*argv)
                self.assertEqual(result.returncode, 0)
                self.assertIn(f"{first[:12]}..{second[:12]}", result.stderr)
                self.assertNotIn("gizmo", (result.stdout + result.stderr).lower())

    def test_push_uses_the_upstream_first(self) -> None:
        first = self.commit("first " + user_path("example"), {"notes.txt": b"clean\n"})
        self.git("update-ref", "refs/heads/base", first)
        self.commit("second", {"other.txt": b"clean\n"})
        self.git("config", "branch.main.remote", ".")
        self.git("config", "branch.main.merge", "refs/heads/base")
        self.assertEqual(self.guard("--push").returncode, 0)
        self.git("config", "--unset", "branch.main.merge")
        self.assertEqual(self.guard("--push").returncode, 1)

    def test_push_takes_refs_from_the_environment(self) -> None:
        first = self.commit("first " + user_path("example"), {"notes.txt": b"clean\n"})
        self.commit("second", {"other.txt": b"clean\n"})
        env = {"PRE_COMMIT_FROM_REF": first, "PRE_COMMIT_TO_REF": "HEAD"}
        self.assertEqual(self.guard("--push", env=env).returncode, 0)
        self.assertEqual(self.guard("--push").returncode, 1)

    def test_flags_win_over_the_environment(self) -> None:
        first = self.commit("first " + user_path("example"), {"notes.txt": b"clean\n"})
        self.commit("second", {"other.txt": b"clean\n"})
        env = {"PRE_COMMIT_FROM_REF": "missing-ref", "PRE_COMMIT_TO_REF": "HEAD"}
        flags = ["--push", "--from-ref", first, "--to-ref", "HEAD"]
        self.assertEqual(self.guard(*flags, env=env).returncode, 0)
        self.assertEqual(self.guard("--push", env=env).returncode, 1)

    def test_missing_refs_check_messages_and_never_select_ci(self) -> None:
        self.commit("first " + user_path("example"), {"notes.txt": b"clean\n"})
        env = {"PRE_COMMIT_FROM_REF": "0" * 40, "PRE_COMMIT_TO_REF": "missing-ref"}
        result = self.guard("--push", env=env)
        self.assertEqual(result.returncode, 1)
        self.assertIn("rule 2", result.stdout)

    def test_github_actions_beats_push(self) -> None:
        self.commit("first " + user_path("example"), {"notes.txt": b"the example user\n"})
        self.assertEqual(self.guard("--push", env={"GITHUB_ACTIONS": "true"}).returncode, 0)

    def test_ci_reads_head_and_no_messages(self) -> None:
        self.commit("first " + user_path("example"), {"notes.txt": b"clean\n"})
        self.assertEqual(self.guard("--ci").returncode, 0)
        self.commit("second", {"other.txt": (user_path("example") + "\n").encode()})
        result = self.guard("--ci")
        self.assertEqual(result.returncode, 1)
        self.assertIn("other.txt:1: rule 2", result.stdout)

    def test_ci_checks_a_listed_word_in_a_file_name(self) -> None:
        self.write_list("gizmo\n")
        self.commit("first", {"gizmo.txt": b"clean\n"})
        result = self.guard("--ci")
        self.assertEqual(result.returncode, 1)
        self.assertIn("rule 1: file name", result.stdout)
        self.assertNotIn("gizmo", (result.stdout + result.stderr).lower())

    def test_ci_reads_the_list_when_it_is_present(self) -> None:
        self.write_list("widget\n")
        self.commit("first", {"notes.txt": b"a widget here\n"})
        result = self.guard("--ci")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("widget", (result.stdout + result.stderr).lower())

    def test_ci_without_the_list_warns_and_passes(self) -> None:
        self.commit("first", {"notes.txt": b"clean\n"})
        result = self.guard("--ci")
        self.assertEqual(result.returncode, 0)
        self.assertIn("the owner-specific checks are off", result.stderr)


class UsageAndFailureCliTests(RepoCase):
    def test_no_mode_exits_2_with_one_line(self) -> None:
        result = self.guard()
        self.assertEqual(result.returncode, 2)
        self.assertIn("choose a mode", result.stderr)

    def test_two_modes_exit_2(self) -> None:
        self.assertEqual(self.guard("--staged", "--push").returncode, 2)

    def test_a_bad_range_exits_2(self) -> None:
        self.assertEqual(self.guard("--range", "nodots").returncode, 2)

    def test_a_missing_git_is_a_failure_never_a_pass(self) -> None:
        self.stage("notes.txt", b"clean\n")
        result = self.guard("--staged", env={"PATH": str(self.home)})
        self.assertEqual(result.returncode, 2)
        self.assertIn("git could not be started", result.stderr)
        self.assertIn("nothing was checked", result.stderr)


class InternalErrorTests(TempHomeCase):
    def test_an_unexpected_exception_prints_one_line_and_exits_2(self) -> None:
        def broken(args: Sequence[str]) -> bytes:
            raise ValueError("unexpected")

        stdout, stderr = io.StringIO(), io.StringIO()
        env = {"USERPROFILE": str(self.home), "HOME": str(self.home)}
        with mock.patch.dict(os.environ, env), mock.patch.object(
            guard, "make_git_runner", return_value=broken
        ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            os.environ.pop("GITHUB_ACTIONS", None)
            code = guard.main(["--staged"])
        self.assertEqual(code, 2)
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(stderr.getvalue(), "repo guard: internal error ValueError: nothing was checked\n")


class ConfigTests(unittest.TestCase):
    def test_the_guard_imports_only_the_standard_library(self) -> None:
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        modules: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                modules.add((node.module or "").split(".")[0])
        self.assertTrue(modules)
        self.assertTrue(modules <= set(sys.stdlib_module_names), sorted(modules))

    def test_only_the_output_functions_print(self) -> None:
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        printers: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                for inner in ast.walk(node):
                    if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name) and inner.func.id == "print":
                        printers.add(node.name)
        self.assertEqual(printers, {"say", "report"})

    def test_both_hook_ids_are_registered_in_order_with_one_stage_each(self) -> None:
        blocks = hook_blocks((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
        staged = blocks["repo-guard"]
        pushed = blocks["repo-guard-push"]
        self.assertIn("name: repo guard (staged)", staged)
        self.assertIn("entry: python devtools/repo_guard.py --staged", staged)
        self.assertIn("stages: [pre-commit]", staged)
        self.assertIn("name: repo guard (push)", pushed)
        self.assertIn("entry: python devtools/repo_guard.py --push", pushed)
        self.assertIn("stages: [pre-push]", pushed)
        for block in (staged, pushed):
            self.assertIn("language: python", block)
            self.assertIn("pass_filenames: false", block)
            self.assertIn("always_run: true", block)
            self.assertNotIn("additional_dependencies", block)
        order = list(blocks)
        self.assertLess(order.index("mypy"), order.index("repo-guard"))
        self.assertLess(order.index("repo-guard-push"), order.index("unit-tests"))

    def test_mypy_checks_devtools(self) -> None:
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertIn("devtools", data["tool"]["mypy"]["files"])


class TrackedIgnoredFileTests(RepoCase):
    def force_stage(self, name: str, data: bytes) -> None:
        self.write(name, data)
        self.git("add", "-f", "--", name)

    def ignore_logs(self) -> None:
        self.write(".gitignore", b"*.log\n")

    def test_tracked_ignored_file_fails_in_staged_mode(self) -> None:
        self.ignore_logs()
        self.force_stage("debug.log", b"x\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("debug.log: tracked file matches the ignore rules", result.stdout)

    def test_tracked_ignored_file_fails_in_push_mode(self) -> None:
        self.commit("first", {".gitignore": b"*.log\n"})
        self.force_stage("debug.log", b"x\n")
        self.git("commit", "-q", "-m", "second")
        result = self.guard("--push")
        self.assertEqual(result.returncode, 1)
        self.assertIn("debug.log: tracked file matches the ignore rules", result.stdout)

    def test_tracked_ignored_file_fails_in_ci_mode(self) -> None:
        self.commit("first", {".gitignore": b"*.log\n"})
        self.force_stage("debug.log", b"x\n")
        self.git("commit", "-q", "-m", "second")
        result = self.guard("--ci")
        self.assertEqual(result.returncode, 1)
        self.assertIn("debug.log: tracked file matches the ignore rules", result.stdout)

    def test_a_tracked_ignored_file_at_the_root_fails_from_a_subfolder(self) -> None:
        self.commit("first", {".gitignore": b"*.log\n"})
        self.force_stage("debug.log", b"x\n")
        self.git("commit", "-q", "-m", "second")
        (self.repo / "sub").mkdir()
        for argv in (["--staged"], ["--push"], ["--ci"]):
            with self.subTest(argv=argv):
                result = self.guard(*argv, cwd=self.repo / "sub")
                self.assertEqual(result.returncode, 1)
                self.assertIn("debug.log: tracked file matches the ignore rules", result.stdout)

    def test_no_tracked_ignored_file_passes(self) -> None:
        self.ignore_logs()
        self.stage("notes.txt", b"clean\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_path_with_space_is_printed_unquoted(self) -> None:
        self.ignore_logs()
        self.force_stage("my notes.log", b"x\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("my notes.log: tracked file matches the ignore rules", result.stdout)
        self.assertNotIn('"', result.stdout)

    def test_non_ascii_path_is_printed_as_written(self) -> None:
        self.ignore_logs()
        self.force_stage("café.log", b"x\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("café.log: tracked file matches the ignore rules", result.stdout)
        self.assertNotIn('"', result.stdout)
        self.assertNotIn("\\xe9", result.stdout)

    def test_non_ascii_finding_under_an_ascii_console_exits_1_without_traceback(self) -> None:
        self.ignore_logs()
        self.force_stage("café.log", b"x\n")
        result = self.guard("--staged", env={"PYTHONIOENCODING": "ascii"})
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("caf\\xe9.log: tracked file matches the ignore rules", result.stdout)

    def test_listed_word_in_a_tracked_path_is_withheld(self) -> None:
        self.write_list("gizmo\n")
        self.ignore_logs()
        self.force_stage("gizmo.log", b"x\n")
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 1)
        line = r"<path withheld, blob [0-9a-f]{12}>: tracked file matches the ignore rules"
        self.assertRegex(result.stdout, "(?m)^" + line + "$")
        self.assertNotIn("gizmo", (result.stdout + result.stderr).lower())


class ProjectTableTests(RepoCase):
    def test_project_table_fails(self) -> None:
        self.commit("first", {"pyproject.toml": b'[project]\nname = "demo"\n'})
        for argv in (["--push"], ["--ci"]):
            with self.subTest(argv=argv):
                result = self.guard(*argv)
                self.assertEqual(result.returncode, 1)
                self.assertIn("pyproject.toml: project table:", result.stdout)

    def test_project_inline_value_fails(self) -> None:
        self.commit("first", {"pyproject.toml": b'project = { name = "demo" }\n'})
        for argv in (["--push"], ["--ci"]):
            with self.subTest(argv=argv):
                result = self.guard(*argv)
                self.assertEqual(result.returncode, 1)
                self.assertIn("pyproject.toml: project table:", result.stdout)

    def test_tool_tables_pass(self) -> None:
        text = b'[tool.ruff]\nline-length = 120\n\n[tool.mypy]\nstrict = true\n\n[tool.project]\nkind = "demo"\n'
        self.commit("first", {"pyproject.toml": text})
        for argv in (["--push"], ["--ci"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.guard(*argv).returncode, 0)

    def test_unparseable_file_fails(self) -> None:
        self.commit("first", {"pyproject.toml": b"[tool.ruff\n"})
        for argv in (["--push"], ["--ci"]):
            with self.subTest(argv=argv):
                result = self.guard(*argv)
                self.assertEqual(result.returncode, 1)
                self.assertIn("pyproject.toml: project table: pyproject.toml does not parse as TOML", result.stdout)

    def test_byte_order_mark_is_ignored(self) -> None:
        self.commit("first", {"pyproject.toml": b"\xef\xbb\xbf[tool.ruff]\nline-length = 120\n"})
        for argv in (["--push"], ["--ci"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.guard(*argv).returncode, 0)

    def test_byte_order_mark_does_not_hide_the_project_table(self) -> None:
        self.commit("first", {"pyproject.toml": b'\xef\xbb\xbf[project]\nname = "demo"\n'})
        for argv in (["--push"], ["--ci"]):
            with self.subTest(argv=argv):
                result = self.guard(*argv)
                self.assertEqual(result.returncode, 1)
                self.assertIn(
                    "pyproject.toml: project table: a top-level project table would make this a package to install",
                    result.stdout,
                )
                self.assertNotIn("does not parse", result.stdout)

    def test_missing_file_passes(self) -> None:
        self.commit("first", {"notes.txt": b"clean\n"})
        for argv in (["--push"], ["--ci"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.guard(*argv).returncode, 0)

    def test_not_run_in_staged_mode(self) -> None:
        self.stage("pyproject.toml", b'[project]\nname = "demo"\n')
        result = self.guard("--staged")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_the_table_is_read_from_the_commit_not_the_working_tree(self) -> None:
        self.commit("first", {"pyproject.toml": b'[tool.ruff]\nline-length = 120\n'})
        self.write("pyproject.toml", b'[project]\nname = "demo"\n')
        self.assertEqual(self.guard("--ci").returncode, 0)

    def test_the_pure_rule_judges_plain_text(self) -> None:
        self.assertEqual(guard.judge_project_table(None), [])
        self.assertEqual(guard.judge_project_table('[project]\nname = "demo"\n'), [guard.RULE_PROJECT])
        self.assertEqual(guard.judge_project_table('[tool.project]\nkind = "demo"\n'), [])
        self.assertEqual(guard.judge_project_table("[tool.ruff\n"), [guard.RULE_TOML])


class OutgoingIdentityTests(RepoCase):
    def test_noreply_author_and_committer_pass(self) -> None:
        self.commit_as(PLACEHOLDER_MAIL, PLACEHOLDER_MAIL, "first")
        self.assertEqual(self.guard("--push").returncode, 0)

    def test_noreply_committer_address_passes(self) -> None:
        self.commit_as(PLACEHOLDER_MAIL, "noreply@github.com", "first")
        self.assertEqual(self.guard("--push").returncode, 0)

    def test_other_author_fails(self) -> None:
        sha = self.commit_as(OTHER_MAIL, PLACEHOLDER_MAIL, "first")
        result = self.guard("--push")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{sha[:12]}: identity: author is not a GitHub no-reply address", result.stdout)

    def test_other_committer_fails(self) -> None:
        sha = self.commit_as(PLACEHOLDER_MAIL, OTHER_MAIL, "first")
        result = self.guard("--push")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{sha[:12]}: identity: committer is not a GitHub no-reply address", result.stdout)

    def test_finding_prints_no_address(self) -> None:
        sha = self.commit_as(OTHER_MAIL, OTHER_MAIL, "first")
        result = self.guard("--push")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{sha[:12]}: identity: author", result.stdout)
        self.assertIn(f"{sha[:12]}: identity: committer", result.stdout)
        text = result.stdout + result.stderr
        self.assertNotIn("person@", text)
        self.assertNotIn("example.com", text)

    def test_empty_range_passes(self) -> None:
        self.commit_as(OTHER_MAIL, OTHER_MAIL, "first")
        self.assertEqual(self.guard("--range", "HEAD..HEAD").returncode, 0)

    def test_not_run_in_ci_mode(self) -> None:
        self.commit_as(OTHER_MAIL, OTHER_MAIL, "first")
        self.assertEqual(self.guard("--ci").returncode, 0)

    def test_missing_refs_do_not_switch_off_identity_check(self) -> None:
        sha = self.commit_as(OTHER_MAIL, PLACEHOLDER_MAIL, "first")
        env = {"PRE_COMMIT_FROM_REF": "0" * 40, "PRE_COMMIT_TO_REF": "missing-ref"}
        result = self.guard("--push", env=env)
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{sha[:12]}: identity: author", result.stdout)

    def test_old_commit_in_fallback_range_fails(self) -> None:
        first = self.commit_as(OTHER_MAIL, PLACEHOLDER_MAIL, "first")
        self.commit_as(PLACEHOLDER_MAIL, PLACEHOLDER_MAIL, "second")
        result = self.guard("--push")
        self.assertEqual(result.returncode, 1)
        findings = [line for line in result.stdout.splitlines() if "identity:" in line]
        self.assertEqual(findings, [f"{first[:12]}: identity: author is not a GitHub no-reply address"])

    def test_range_and_all_history_check_identity(self) -> None:
        first = self.commit("first", {"notes.txt": b"clean\n"})
        self.commit_as(OTHER_MAIL, PLACEHOLDER_MAIL, "second", {"other.txt": b"clean\n"})
        self.assertEqual(self.guard("--range", f"{first}..HEAD").returncode, 1)
        self.assertEqual(self.guard("--all-history").returncode, 1)

    def test_a_merge_with_another_committer_gives_one_finding(self) -> None:
        self.commit_as(PLACEHOLDER_MAIL, PLACEHOLDER_MAIL, "first")
        self.git("checkout", "-q", "-b", "feature")
        self.commit_as(PLACEHOLDER_MAIL, PLACEHOLDER_MAIL, "feature", {"feature.txt": b"clean\n"})
        self.git("checkout", "-q", "main")
        self.commit_as(PLACEHOLDER_MAIL, PLACEHOLDER_MAIL, "main", {"main.txt": b"clean\n"})
        env = dict(
            self.env,
            GIT_AUTHOR_NAME="example",
            GIT_AUTHOR_EMAIL=PLACEHOLDER_MAIL,
            GIT_COMMITTER_NAME="example",
            GIT_COMMITTER_EMAIL=OTHER_MAIL,
        )
        subprocess.run(
            ["git", "merge", "--no-ff", "-q", "-m", "merge", "feature"],
            cwd=self.repo,
            env=env,
            capture_output=True,
            check=True,
        )
        merge = self.git("rev-parse", "HEAD")
        result = self.guard("--push")
        self.assertEqual(result.returncode, 1)
        findings = [line for line in result.stdout.splitlines() if "identity:" in line]
        self.assertEqual(findings, [f"{merge[:12]}: identity: committer is not a GitHub no-reply address"])

    def test_the_pure_rule_compares_in_lower_case(self) -> None:
        self.assertEqual(guard.judge_identity("Example@Users.NoReply.GitHub.com", "NOREPLY@github.com"), [])
        self.assertEqual(guard.judge_identity(OTHER_MAIL, "noreply@github.com.evil.example"), ["author", "committer"])


class GitMissingTests(RepoCase):
    def test_git_not_found_fails(self) -> None:
        self.commit("first", {"notes.txt": b"clean\n"})
        for argv in (["--staged"], ["--ci"], ["--push"]):
            with self.subTest(argv=argv):
                result = self.guard(*argv, env={"PATH": str(self.home)})
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn("could not be started", result.stderr)
                self.assertNotRegex(result.stderr.lower(), r"\bpass|\bok\b")


if __name__ == "__main__":
    unittest.main()
