"""Checks the import direction of the code, as harness/architecture/code-structure.md states it.

Standard library only: ast, pathlib and unittest. It reads the source files of live_resource_monitor/ and tools/ as
text and imports none of them, so it starts no monitor, socket or thread and needs no Windows DLL. Every finding is
named as path:line, with its rule id and the import.
"""

import ast
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PACKAGE_NAME = "live_resource_monitor"
PACKAGE = ROOT / PACKAGE_NAME
TOOLS = ROOT / "tools"

LAYERS = {  # the layer table in harness/architecture/code-structure.md
    "__init__": "domain", "addresses": "domain", "diagnosis": "domain", "thresholds": "domain",
    "store": "application",
    "cpu": "adapter", "gpu": "adapter", "netmon": "adapter", "demo": "adapter", "server": "adapter",
    "__main__": "entry", "app": "entry",
}
ALLOWED = {
    "domain": {"domain"},
    "application": {"domain", "application"},
    "adapter": {"domain"},
    "entry": {"domain", "application", "adapter", "entry"},
}
DOMAIN_STDLIB = {"__future__", "collections", "copy", "dataclasses", "enum", "functools", "ipaddress",
                 "itertools", "json", "math", "operator", "re", "statistics", "typing"}
DOMAIN_EXCEPTIONS = {"thresholds": {"os", "tempfile", "open"}}  # the limits file: deviation K4
APPLICATION_FORBIDDEN = {"ctypes", "winreg", "socket", "subprocess"}
WINDOWS_SOURCES = {"cpu", "gpu", "netmon"}

# Self-test samples: (module key, source text, the rule that must flag it).
BAD_SAMPLES = [
    ("diagnosis", "import time\n", "A2"),
    ("diagnosis", "def read():\n    return open('limits.json')\n", "A2"),
    ("addresses", "from live_resource_monitor import netmon\n", "A1"),
    ("addresses", "from . import server\n", "A1"),
    ("demo", "from live_resource_monitor.netmon import PingWindow\n", "A1"),
    ("demo", "def build():\n    from live_resource_monitor.netmon import PingWindow\n", "A1"),
    ("store", "from live_resource_monitor.app import main\n", "A1"),
    ("store", "import socket\n", "A3"),
    ("app", "from live_resource_monitor.cpu import CpuCollector\n", "A7"),
    ("app", "def build():\n    from live_resource_monitor.cpu import CpuCollector\n", "A7"),
    ("tools/find_game_server", "import live_resource_monitor.store\n", "A1"),
]
GOOD_SAMPLES = [
    ("diagnosis", "import math\n"),
    ("demo", "from live_resource_monitor.addresses import validate_game_server\n"),
    ("app", "def _real_cpu():\n    from live_resource_monitor.cpu import CpuCollector\n    return CpuCollector()\n"),
    ("thresholds", "import tempfile\n"),
]


def source_name(key):
    """The path of a module key, as a finding names it."""
    if key.startswith("tools/"):
        return key + ".py"
    return PACKAGE_NAME + "/" + key.replace(".", "/") + ".py"


def package_sources():
    """Module key -> path, for every .py file under live_resource_monitor/ (recursive)."""
    found = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        found[".".join(path.relative_to(PACKAGE).with_suffix("").parts)] = path
    return found


def tool_sources():
    """Key 'tools/<path>' -> path, for every .py file under tools/ (recursive)."""
    found = {}
    for path in sorted(TOOLS.rglob("*.py")):
        found["tools/" + "/".join(path.relative_to(TOOLS).with_suffix("").parts)] = path
    return found


class _Import:
    """One import name: its line, its module ('' for `from . import x`), its names, its level and its scopes."""

    def __init__(self, line, module, names, level, scopes):
        self.line = line
        self.module = module
        self.names = names
        self.level = level
        self.scopes = scopes


class _Walker(ast.NodeVisitor):
    """Collects every import (also inside functions, try and if blocks) and every bare call of open()."""

    def __init__(self):
        self.imports = []
        self.opens = []
        self.scopes = []

    def _function(self, node):
        self.scopes.append(node.name)
        self.generic_visit(node)
        self.scopes.pop()

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function

    def visit_Import(self, node):
        for alias in node.names:
            self.imports.append(_Import(node.lineno, alias.name, [], 0, tuple(self.scopes)))

    def visit_ImportFrom(self, node):
        names = [alias.name for alias in node.names]
        self.imports.append(_Import(node.lineno, node.module or "", names, node.level, tuple(self.scopes)))

    def visit_Call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id == "open":
            self.opens.append(node.lineno)
        self.generic_visit(node)


def read_imports(source):
    """The imports and the lines of bare open() calls in a source text. Raises SyntaxError if it does not parse."""
    walker = _Walker()
    walker.visit(ast.parse(source))
    return walker.imports, walker.opens


def _read(path):
    """The text of a source file, decoded as UTF-8 (the encoding of the repository)."""
    return path.read_bytes().decode("utf-8")


def _unreadable(key, error):
    """The finding for a file that is not UTF-8 text or does not parse. The line is 0 when the reader gives none."""
    if isinstance(error, UnicodeDecodeError):
        line = error.object.count(b"\n", 0, error.start) + 1
        return f"{source_name(key)}:{line}: PARSE: the file is not valid UTF-8 ({error.reason})"
    return f"{source_name(key)}:{error.lineno or 0}: PARSE: the file does not parse ({error.msg})"


def key_for(parts):
    """The module key a dotted name names: the longest known key it starts with, else its first part."""
    for end in range(len(parts), 0, -1):
        name = ".".join(parts[:end])
        if name in LAYERS:
            return name
    return parts[0]


def package_targets(found):
    """The package module keys an import names. An import from outside the package gives []."""
    if found.level:  # a relative import: its module is inside the package
        base = found.module.split(".") if found.module else []
    else:
        parts = found.module.split(".")
        if parts[0] != PACKAGE_NAME:
            return []
        base = parts[1:]
    if not found.names:  # import live_resource_monitor.a.b, or import live_resource_monitor
        return [key_for(base)] if base else ["__init__"]
    targets = []
    for name in found.names:  # from a.b import c: c is a module when a.b.c is a known key
        dotted = ".".join(base + [name])
        if dotted in LAYERS:
            targets.append(dotted)
        elif base:
            targets.append(key_for(base))
        else:
            targets.append(key_for([name]))
    return targets


def outside_top(found):
    """The top-level name of an import from outside the package; None for a package or a relative import."""
    if found.level or not found.module:
        return None
    top = found.module.split(".")[0]
    return None if top == PACKAGE_NAME else top


def statement(found):
    """The import as written, for a finding."""
    if found.names:
        return "from " + "." * found.level + found.module + " import " + ", ".join(found.names)
    return "import " + found.module


def finding(key, line, rule, text):
    return f"{source_name(key)}:{line}: {rule}: {text}"


def check_import_direction(key, source):
    """A1: a package module imports only from the layers its own layer allows."""
    if key not in LAYERS:
        return []
    layer = LAYERS[key]
    imports, _ = read_imports(source)
    findings = []
    for found in imports:
        for target in package_targets(found):
            if target in LAYERS and LAYERS[target] not in ALLOWED[layer]:
                text = f"{statement(found)} ({layer} may not import {LAYERS[target]})"
                findings.append(finding(key, found.line, "A1", text))
                break
    return findings


def check_domain(key, source):
    """A2: a domain module imports only the standard modules in its list, and opens no file."""
    if LAYERS.get(key) != "domain":
        return []
    imports, opens = read_imports(source)
    allowed = DOMAIN_EXCEPTIONS.get(key, set())
    findings = []
    for found in imports:
        top = outside_top(found)
        if top is not None and top not in DOMAIN_STDLIB and top not in allowed:
            findings.append(finding(key, found.line, "A2", statement(found)))
    if "open" not in allowed:
        for line in opens:
            findings.append(finding(key, line, "A2", "call of open()"))
    return findings


def check_application(key, source):
    """A3: an application module imports none of the platform modules."""
    if LAYERS.get(key) != "application":
        return []
    imports, _ = read_imports(source)
    return [finding(key, found.line, "A3", statement(found))
            for found in imports if outside_top(found) in APPLICATION_FORBIDDEN]


def check_composition(key, source):
    """A7: app imports cpu, gpu and netmon only inside a function whose name starts with _real_."""
    if key != "app":
        return []
    imports, _ = read_imports(source)
    findings = []
    for found in imports:
        if any(target in WINDOWS_SOURCES for target in package_targets(found)):
            if not any(scope.startswith("_real_") for scope in found.scopes):
                findings.append(finding(key, found.line, "A7", statement(found)))
    return findings


def check_tool_isolated(key, source):
    """A1: a tool in tools/ imports nothing from the package."""
    if not key.startswith("tools/"):
        return []
    imports, _ = read_imports(source)
    return [finding(key, found.line, "A1", statement(found)) for found in imports if package_targets(found)]


def check_package_not_tool(key, source):
    """A1: no package module imports tools or find_game_server, counted by the top-level module name."""
    if key not in LAYERS:
        return []
    imports, _ = read_imports(source)
    findings = []
    for found in imports:
        top = found.module.split(".")[0]
        if top in ("tools", "find_game_server"):
            findings.append(finding(key, found.line, "A1", statement(found)))
    return findings


def check_exceptions(sources):
    """Each DOMAIN_EXCEPTIONS entry is still used by its module: an outside import or a bare open() call."""
    findings = []
    for key, names in DOMAIN_EXCEPTIONS.items():
        if key not in sources:
            findings.append(f"{source_name(key)}: DOMAIN_EXCEPTIONS names a module with no file")
            continue
        try:
            imports, opens = read_imports(_read(sources[key]))
        except (UnicodeDecodeError, SyntaxError) as error:
            findings.append(_unreadable(key, error))
            continue
        used = {outside_top(found) for found in imports} - {None}
        if opens:
            used.add("open")
        for name in sorted(names - used):
            findings.append(f"{source_name(key)}: EXCEPTION: DOMAIN_EXCEPTIONS entry {name!r} is no longer used")
    return findings


def run_check(check, sources):
    """Run a per-file check over sources. A file that is not UTF-8 or does not parse is a finding, not a crash."""
    findings = []
    for key, path in sources.items():
        try:
            findings.extend(check(key, _read(path)))
        except (UnicodeDecodeError, SyntaxError) as error:
            findings.append(_unreadable(key, error))
    return findings


def findings_for(key, source):
    """Every per-file check, for one module key and one source text. Used by the self test."""
    findings = []
    for check in (check_import_direction, check_domain, check_application, check_composition,
                  check_tool_isolated, check_package_not_tool):
        findings.extend(check(key, source))
    return findings


def rules_of(findings):
    """The rule id of each finding (the text between the first and second colon-space)."""
    return [text.split(": ", 2)[1] for text in findings]


class LayerMapTest(unittest.TestCase):
    def test_every_module_has_a_layer_and_no_entry_is_stale(self):
        modules = package_sources()
        tools = tool_sources()
        # An empty or wrong scan must fail, so the scan must find these files.
        for key in ("app", "server", "diagnosis"):
            self.assertIn(key, modules)
        self.assertIn("tools/find_game_server", tools)
        findings = []
        for key in sorted(set(modules) - set(LAYERS)):
            findings.append(f"{source_name(key)}: MAP: a module with no layer; add it to LAYERS and to the layer table")
        for key in sorted(set(LAYERS) - set(modules)):
            findings.append(f"{source_name(key)}: MAP: a LAYERS entry with no file")
        self.assertEqual(findings, [])


class ImportDirectionTest(unittest.TestCase):
    def test_imports_follow_the_layer_table(self):
        self.assertEqual(run_check(check_import_direction, package_sources()), [])

    def test_the_finder_tool_and_the_package_do_not_import_each_other(self):
        self.assertEqual(run_check(check_tool_isolated, tool_sources()), [])
        self.assertEqual(run_check(check_package_not_tool, package_sources()), [])


class DomainPurityTest(unittest.TestCase):
    def test_domain_imports_only_pure_modules_and_opens_no_file(self):
        self.assertEqual(run_check(check_domain, package_sources()), [])


class ApplicationTest(unittest.TestCase):
    def test_application_imports_no_platform_module(self):
        self.assertEqual(run_check(check_application, package_sources()), [])


class CompositionTest(unittest.TestCase):
    def test_app_imports_windows_sources_only_in_real_helpers(self):
        self.assertEqual(run_check(check_composition, package_sources()), [])


class ExceptionTest(unittest.TestCase):
    def test_every_exception_is_still_used(self):
        self.assertEqual(check_exceptions(package_sources()), [])


class CheckSelfTest(unittest.TestCase):
    def test_each_check_flags_its_bad_sample_and_passes_its_good_one(self):
        for key, source, rule in BAD_SAMPLES:
            with self.subTest(flagged=f"{key}: {' '.join(source.split())}"):
                findings = findings_for(key, source)
                self.assertIn(rule, rules_of(findings), findings)
        for key, source in GOOD_SAMPLES:
            with self.subTest(passed=f"{key}: {' '.join(source.split())}"):
                self.assertEqual(findings_for(key, source), [])


if __name__ == "__main__":
    unittest.main()
