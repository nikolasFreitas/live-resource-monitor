"""Policy checks that review alone used to protect: C1 and C10 in harness/architecture/constraints.md.

- Imports: the collector and server modules (cpu, gpu, netmon, server) import only the standard library or this
  package. Imports inside functions count.
- Environment: the only environment reads are the four os.environ.get("SystemRoot", ...) and os.environ["SystemRoot"]
  reads. No getenv, putenv, environb, `env=` keyword or other os.environ use, in the package or in tools/.
- Page: the page and the other text under static/ hold no C10 pattern and no address outside the PC. The folder
  static/vendor/ (the bundled library) is skipped: VENDOR_SKIP_DIR.

Each check proves it fires on known bad samples, and fails when its scan finds none of its expected files. A file that
does not parse, or is not UTF-8, fails its test. Not checked: aliases of os.environ, importlib, __import__ and getattr;
review must catch them. tests/ is not scanned.

Standard library only: ast, pathlib, re, sys and unittest. It imports nothing from live_resource_monitor, so it starts
no monitor, socket or thread. Every hit is reported as path:line: text, all of them.
"""

import ast
import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PACKAGE_NAME = "live_resource_monitor"
PACKAGE = ROOT / PACKAGE_NAME
TOOLS = ROOT / "tools"
STATIC = PACKAGE / "static"
STATIC_INDEX = STATIC / "index.html"

IMPORT_SCOPE = [PACKAGE / name for name in ("cpu.py", "gpu.py", "netmon.py", "server.py")]
ENV_EXPECTED = [PACKAGE / "app.py", *IMPORT_SCOPE, TOOLS / "find_game_server.py"]
PAGE_SUFFIXES = (".html", ".css", ".js", ".svg", ".json")
VENDOR_SKIP_DIR = "vendor"  # the bundled library: static/vendor/ is not scanned. #22 removes this skip.

SYSTEM_ROOT = "SystemRoot"
ENV_FROM_OS = {"environ", "environb", "getenv", "putenv"}  # names that `from os import` must not bring in
ENV_ATTRIBUTES = {"environb", "getenv", "putenv"}  # os.<name> that is never allowed

C10_RULES = [re.compile(pattern) for pattern in (
    r"innerHTML",
    r"outerHTML",
    r"insertAdjacentHTML",
    r"document\.write",
    r"\beval\b",
    r"new\s+Function\b",
    r"\.save\s*\(",
    r"\brenderCB\b",
)]
URL_RULES = [re.compile(pattern, re.IGNORECASE) for pattern in (
    r"\b(?:https?|wss?)://[^\s'\"`()<>]",  # a scheme followed by a host character
    r"[\"'(]//[A-Za-z0-9]",  # protocol-relative, quoted or inside url(
)]


def rel(path):
    """A file as a hit names it: relative to the repository root, with forward slashes."""
    return path.relative_to(ROOT).as_posix()


def python_files():
    """Every .py file under live_resource_monitor/ and tools/ (the environment scope)."""
    return sorted([*PACKAGE.rglob("*.py"), *TOOLS.rglob("*.py")])


def in_page_scope(path):
    """True for a page or text file under static/ (the suffix in any letter case), outside the vendored folder."""
    parts = path.relative_to(STATIC).parts
    return path.suffix.lower() in PAGE_SUFFIXES and parts[0] != VENDOR_SKIP_DIR


def page_files():
    """The page and the other text files under static/, except the vendored library folder (the page scope)."""
    return sorted(path for path in STATIC.rglob("*") if path.is_file() and in_page_scope(path))


def expected_findings(expected, scanned):
    """A finding for each expected file that is missing or that the scan did not reach. An empty scan fails."""
    return [f"{rel(path)}: SCOPE: expected file is missing or not in the scan"
            for path in expected if not path.is_file() or path not in scanned]


def text_hits(label, data, check):
    """The hits of check(label, text) over the bytes of one file. Bytes that are not UTF-8 are a hit, never a skip."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        line = data.count(b"\n", 0, error.start) + 1
        return [f"{label}:{line}: not valid UTF-8 ({error.reason})"]
    if text.startswith("\ufeff"):
        text = text[1:]
    return check(label, text)


def scan(paths, check):
    """The hits of check(label, text) over each file. A file that is not UTF-8 is a hit, never a skip."""
    hits = []
    for path in paths:
        if not path.is_file():
            continue  # expected_findings reports a file that is not there
        hits.extend(text_hits(rel(path), path.read_bytes(), check))
    return hits


def hit(label, lines, lineno):
    """One hit as path:line: text, with the source line stripped."""
    return f"{label}:{lineno}: {lines[lineno - 1].strip()}"


def parse_python(label, text):
    """(tree, None), or (None, finding) when the text does not parse. A file that does not parse fails."""
    try:
        return ast.parse(text), None
    except (SyntaxError, ValueError) as error:
        line = getattr(error, "lineno", None) or 0
        reason = getattr(error, "msg", None) or str(error)
        return None, f"{label}:{line}: does not parse ({reason})"


def allowed_import(name):
    """True for a standard library module or this package; only the top-level name counts."""
    top = name.split(".")[0]
    return top in sys.stdlib_module_names or top == PACKAGE_NAME


def import_hits(label, text):
    """Imports of a top-level name that is neither standard library nor this package, anywhere in the file.
    Relative imports pass."""
    tree, problem = parse_python(label, text)
    if problem:
        return [problem]
    linenos = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module or ""]
        else:
            continue
        if not all(allowed_import(name) for name in names):
            linenos.add(node.lineno)
    lines = text.split("\n")
    return [hit(label, lines, lineno) for lineno in sorted(linenos)]


def is_name(node, name):
    return isinstance(node, ast.Name) and node.id == name


def is_text(node, value):
    """True for a string literal equal to value."""
    return isinstance(node, ast.Constant) and type(node.value) is str and node.value == value


def system_root_read(node, parents):
    """True only for os.environ.get("SystemRoot", default) and a read of os.environ["SystemRoot"]."""
    parent = parents.get(node)
    if isinstance(parent, ast.Attribute) and parent.attr == "get" and parent.value is node:
        call = parents.get(parent)
        return (isinstance(call, ast.Call) and call.func is parent and len(call.args) == 2
                and not call.keywords and is_text(call.args[0], SYSTEM_ROOT))
    if isinstance(parent, ast.Subscript) and parent.value is node and isinstance(parent.ctx, ast.Load):
        return is_text(parent.slice, SYSTEM_ROOT)
    return False


def env_hits(label, text):
    """Environment reads other than the four SystemRoot reads: os.getenv, os.putenv, os.environb, `from os import`
    of environ, environb, getenv or putenv, any keyword argument named env, and any other use of os.environ."""
    tree, problem = parse_python(label, text)
    if problem:
        return [problem]
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    linenos = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and is_name(node.value, "os"):
            if node.attr in ENV_ATTRIBUTES or (node.attr == "environ" and not system_root_read(node, parents)):
                linenos.add(node.lineno)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "os":
            if any(alias.name in ENV_FROM_OS for alias in node.names):
                linenos.add(node.lineno)
        elif isinstance(node, ast.Call):
            linenos.update(keyword.lineno for keyword in node.keywords if keyword.arg == "env")
    lines = text.split("\n")
    return [hit(label, lines, lineno) for lineno in sorted(linenos)]


def page_hits(label, text, rules):
    """Each line that a rule matches, once. The rules run on the whole text, so a match may span lines."""
    linenos = set()
    for rule in rules:
        for match in rule.finditer(text):
            linenos.add(text.count("\n", 0, match.start()) + 1)
    lines = text.split("\n")
    return [hit(label, lines, lineno) for lineno in sorted(linenos)]


def c10_hits(label, text):
    return page_hits(label, text, C10_RULES)


def url_hits(label, text):
    return page_hits(label, text, URL_RULES)


def sample_hits(check, text):
    """Hits for a known Python sample. The sample must parse first, or a flag could come from a typo in it."""
    ast.parse(text)
    return check("sample.py", text)


class ImportPolicyTest(unittest.TestCase):
    def test_the_collectors_and_the_server_import_only_the_standard_library(self):
        findings = expected_findings(IMPORT_SCOPE, IMPORT_SCOPE) + scan(IMPORT_SCOPE, import_hits)
        self.assertEqual(findings, [])

    def test_the_import_check_flags_a_third_party_import(self):
        for text in ("import requests\n", "from yaml import load\n", "def fetch():\n    import requests\n"):
            with self.subTest(flagged=text):
                self.assertTrue(sample_hits(import_hits, text))
        for text in ("import os.path\n", "from . import x\n", "from live_resource_monitor.addresses import y\n"):
            with self.subTest(passed=text):
                self.assertEqual(sample_hits(import_hits, text), [])


class EnvPolicyTest(unittest.TestCase):
    def test_the_only_environment_reads_are_the_system_root_reads(self):
        files = python_files()
        findings = expected_findings(ENV_EXPECTED, files) + scan(files, env_hits)
        self.assertEqual(findings, [])

    def test_the_env_check_flags_each_other_form(self):
        flagged = [
            'import os\nos.getenv("HOME")\n',
            'import os\nos.environ["PATH"]\n',
            'import os\nos.putenv("A", "1")\n',
            "import os\nos.environb\n",
            "from os import environ\n",
            "from os import getenv\n",
            "import subprocess\nsubprocess.run(args, env={})\n",
            "import os\nos.environ.get(name)\n",
        ]
        for text in flagged:
            with self.subTest(flagged=text):
                self.assertTrue(sample_hits(env_hits, text))
        passed = [
            'import os\nos.environ.get("SystemRoot", "C:\\\\Windows")\n',
            'import os\nos.environ["SystemRoot"]\n',
        ]
        for text in passed:
            with self.subTest(passed=text):
                self.assertEqual(sample_hits(env_hits, text), [])


class PagePolicyTest(unittest.TestCase):
    def test_the_page_has_no_c10_pattern(self):
        files = page_files()
        findings = expected_findings([STATIC_INDEX], files) + scan(files, c10_hits)
        self.assertEqual(findings, [])

    def test_the_page_has_no_outside_url(self):
        files = page_files()
        findings = expected_findings([STATIC_INDEX], files) + scan(files, url_hits)
        self.assertEqual(findings, [])

    def test_the_page_check_flags_each_pattern(self):
        c10_samples = [
            "el.innerHTML = s;",
            "el.outerHTML = s;",
            "el.insertAdjacentHTML('beforeend', s);",
            "document.write(s);",
            "eval(s);",
            "new Function(s);",
            "chart.save(name);",
            "opts.renderCB = f;",
        ]
        url_samples = [
            'const u = "http://example.com/a";',
            "const u = 'HTTPS://example.com/a';",
            "const w = 'wss://host/x';",
            "const s = '//cdn.example.com/x.js';",
            "div.style.background = url(//cdn.example.com/a.png);",
        ]
        passed = ["'ws://' + location.host", '"/vendor/gridstack/gridstack-all.js"', "x // comment"]
        for text in c10_samples:
            with self.subTest(flagged=text):
                self.assertTrue(c10_hits("sample.js", text))
        for text in url_samples:
            with self.subTest(flagged=text):
                self.assertTrue(url_hits("sample.js", text))
        for text in passed:
            with self.subTest(passed=text):
                self.assertEqual(c10_hits("sample.js", text) + url_hits("sample.js", text), [])


class PolicyScopeTest(unittest.TestCase):
    def test_each_scan_found_its_expected_files(self):
        findings = (expected_findings(IMPORT_SCOPE, IMPORT_SCOPE)
                    + expected_findings(ENV_EXPECTED, python_files())
                    + expected_findings([STATIC_INDEX], page_files()))
        self.assertEqual(findings, [])
        # One in-memory sample: an upper-case suffix is in the page scope (no file is read).
        self.assertTrue(in_page_scope(STATIC / "APP.JS"))


class ScanFailureTest(unittest.TestCase):
    """The scan fails where it must: an empty scan, a Python source that does not parse, a file that is not UTF-8."""

    def test_an_empty_scan_fails_for_every_expected_file(self):
        self.assertTrue(expected_findings(IMPORT_SCOPE, []))
        self.assertTrue(expected_findings(ENV_EXPECTED, []))

    def test_a_python_source_that_does_not_parse_gives_a_hit(self):
        for check in (import_hits, env_hits):
            with self.subTest(check=check.__name__):
                hits = check("sample.py", "def broken(:\n")
                self.assertEqual(len(hits), 1)
                self.assertIn("does not parse", hits[0])

    def test_a_file_that_is_not_utf8_gives_a_hit(self):
        hits = text_hits("bad.py", b"x = '\xff'\n", import_hits)
        self.assertEqual(len(hits), 1)
        self.assertTrue(hits[0].startswith("bad.py:1: not valid UTF-8"), hits[0])


if __name__ == "__main__":
    unittest.main()
