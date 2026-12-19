"""Tests for install.cmd, the Windows installer in the project root. Run from the project root:

    python -m pytest tests/test_installer.py -v

Each test runs a copy of install.cmd from a temporary project folder, never the real file. In every copy the two
Windows folder lookups point at two temporary stand-in folders. A run with /dir writes only to the folder given, and
the test checks that both stand-ins stay empty. A run without /dir writes to the stand-ins, so the test checks their
exact contents and clears them. The copy's monitor.cmd is a stub that is never started. Every run's link type goes to
a throwaway key lrm-test-<hex> under Software, never to the real Classes key, and the test deletes it. Only runs
without /dir register the link type; a run with /dir must leave it absent. The real install.cmd is run only by
tests/test_installer_e2e.py, and only on the GitHub-hosted runner.
"""

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

if sys.platform != "win32":
    raise unittest.SkipTest("needs Windows: install.cmd is a Windows command file that makes Windows shortcuts")

# Imported after the check, so other systems skip this file instead of failing on the import.
import winreg  # noqa: E402 - imported after the Windows skip

ROOT = Path(__file__).resolve().parent.parent
INSTALLER = ROOT / "install.cmd"
SYSTEM32 = os.path.join(os.environ["SystemRoot"], "System32")
CMD = os.path.join(SYSTEM32, "cmd.exe")
TASKKILL = os.path.join(SYSTEM32, "taskkill.exe")
POWERSHELL_DIR = os.path.join(SYSTEM32, "WindowsPowerShell", "v1.0")
POWERSHELL = os.path.join(POWERSHELL_DIR, "powershell.exe")
NAME = "Live Resource Monitor.lnk"
USAGE = "Usage: install.cmd [/desktop] [/remove] [/dir FOLDER]"
PROGRAMS_LOOKUP = "[Environment]::GetFolderPath('Programs')"
DESKTOP_LOOKUP = "[Environment]::GetFolderPath('Desktop')"
PROGRAMS_VAR = "$env:LRM_TEST_PROGRAMS"
DESKTOP_VAR = "$env:LRM_TEST_DESKTOP"
DROPPED = "NODEFAULTCURRENTDIRECTORYINEXEPATH"
CLASSES_ROOT = "HKCU:\\Software\\Classes"
CLASSES_VAR = "$env:LRM_TEST_CLASSES"
TEST_KEYS = "Software\\lrm-test-"
LINK_NAME = "live-resource-monitor"
LINK_REGISTERED = "Registered the link live-resource-monitor:start"
LINK_REMOVED = "Removed the link live-resource-monitor:start"
DIR_LINK_LINE = "The link type is not changed with /dir."
OTHER_COPY_LINE = (
    "The link live-resource-monitor:start belongs to another copy; it was left alone. "
    "Run install.cmd here first to point it at this folder, then /remove."
)
SHORTCUT_READ = (
    "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LRM_LNK); "
    "$text=($s.TargetPath,$s.WorkingDirectory,$s.Arguments,$s.Description,$s.WindowStyle) -join [char]10; "
    "[IO.File]::WriteAllText($env:LRM_OUT, $text, (New-Object Text.UTF8Encoding $false))"
)


def installer_text(line_ending=None):
    """The text of install.cmd with its two Windows folder lookups and its link type root replaced by test values.
    With line_ending, every line ending is that one."""
    text = INSTALLER.read_bytes().decode("ascii")
    assert text.count(PROGRAMS_LOOKUP) == 1, "install.cmd must have exactly one Start menu lookup"
    assert text.count(DESKTOP_LOOKUP) == 1, "install.cmd must have exactly one Desktop lookup"
    assert text.count(CLASSES_ROOT) == 1, "install.cmd must have exactly one link type root"
    text = text.replace(PROGRAMS_LOOKUP, PROGRAMS_VAR).replace(DESKTOP_LOOKUP, DESKTOP_VAR)
    text = text.replace(CLASSES_ROOT, CLASSES_VAR)
    assert PROGRAMS_LOOKUP not in text and DESKTOP_LOOKUP not in text and CLASSES_ROOT not in text
    if line_ending is not None:
        text = text.replace("\r\n", "\n").replace("\n", line_ending)
    return text


def make_project(folder, line_ending=None, home=None):
    """Write a project folder: a copy of install.cmd and a stub monitor.cmd that is never started.
    With home, the copy's LRM_HOME is set to that folder instead of the copy's own folder (a drive-root test).
    Returns the copy's install.cmd path."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    installer = folder / "install.cmd"
    text = installer_text(line_ending)
    if home is not None:
        line = 'set "LRM_HOME=%~dp0"'
        assert text.count(line) == 1, "install.cmd must set LRM_HOME once, from %~dp0"
        text = text.replace(line, f'set "LRM_HOME={home}"')
    installer.write_bytes(text.encode("ascii"))
    (folder / "monitor.cmd").write_bytes(b"@echo STUB-MONITOR-STARTED\r\n@exit /b 1\r\n")
    return installer


def check_copy(script):
    """Refuse to run the real install.cmd, or a copy whose folder lookups or link type root were not replaced."""
    path = Path(script)
    if path.resolve() == INSTALLER.resolve():
        raise AssertionError("no test runs the real install.cmd")
    text = path.read_bytes().decode("ascii")
    if PROGRAMS_VAR not in text or DESKTOP_VAR not in text:
        raise AssertionError(f"{path} does not use both test folders")
    if PROGRAMS_LOOKUP in text or DESKTOP_LOOKUP in text:
        raise AssertionError(f"{path} still has a real Windows folder lookup")
    if CLASSES_VAR not in text:
        raise AssertionError(f"{path} does not use the test link type root")
    if CLASSES_ROOT in text:
        raise AssertionError(f"{path} still has the real link type root")


def run_script(script, args, cwd, env, delayed=False):
    """Run `script args` through cmd.exe, as a typed command does. With delayed, cmd.exe runs with delayed expansion
    on (/v:on), as a user's own setting would. Returns (return code, output). Nothing is checked here: the caller
    decides what may run."""
    switches = "/d /v:on" if delayed else "/d"
    command = f'"{CMD}" {switches} /s /c ""{script}" {args}"'
    proc = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
        env=env,
    )
    try:
        out, err = proc.communicate(timeout=120)
    except subprocess.TimeoutExpired as exc:
        subprocess.run([TASKKILL, "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        proc.communicate()
        raise AssertionError(f"timed out after 120 s: {command}") from exc
    return proc.returncode, out + err


def run(script, args, cwd, env, delayed=False):
    """Run a test copy of install.cmd through run_script. The args may or may not include /dir, but the script
    must pass check_copy, so the real install.cmd never runs here. A run that starts the stub monitor.cmd fails."""
    check_copy(script)
    code, output = run_script(script, args, cwd, env, delayed)
    if "STUB-MONITOR-STARTED" in output:
        raise AssertionError(f"the monitor.cmd stub was started: {args}")
    return code, output


def read_shortcut(path):
    """The target, working folder, arguments, description and window style of a shortcut, read back
    with the WScript.Shell object. PowerShell writes them to a UTF-8 file, not to its console, whose
    output is in the OEM code page. Returns the five fields as text."""
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder, "fields.txt")
        proc = subprocess.run(
            [POWERSHELL, "-NoProfile", "-Command", SHORTCUT_READ],
            env={**os.environ, "LRM_LNK": str(path), "LRM_OUT": str(out)},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        if proc.returncode != 0:
            raise AssertionError(proc.stderr)
        fields = out.read_text(encoding="utf-8").split("\n")
    if len(fields) != 5:
        raise AssertionError(f"expected five shortcut fields: {fields!r}")
    return tuple(fields)


def key_exists(subkey):
    """True when a key under HKCU exists."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey):
            return True
    except FileNotFoundError:
        return False


def subkey_names(subkey):
    """The names of the direct subkeys of a key under HKCU."""
    names = []
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
        index = 0
        while True:
            try:
                names.append(winreg.EnumKey(key, index))
            except OSError:  # no more subkeys
                return names
            index += 1


def read_link(subkey):
    """The link key under HKCU as (default value, URL Protocol value, its type, command). The command is the
    default value of shell\\open\\command. Raises FileNotFoundError when the key is absent."""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
        default = winreg.QueryValueEx(key, "")[0]
        protocol, kind = winreg.QueryValueEx(key, "URL Protocol")
        with winreg.OpenKey(key, "shell\\open\\command") as command_key:
            command = winreg.QueryValueEx(command_key, "")[0]
    return default, protocol, kind, command


def write_link_key(subkey, command):
    """Write a link key under HKCU as another copy would register it: the default value and URL Protocol, and
    shell\\open\\command with `command`, unless command is None. Only the throwaway keys under Software are written."""
    if not subkey.startswith(TEST_KEYS):
        raise AssertionError(f"refusing to write {subkey}")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, subkey) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:Live Resource Monitor")
        winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
    if command is not None:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, subkey + "\\shell\\open\\command") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)


def delete_test_key(subkey):
    """Delete a key under HKCU with all its subkeys. A missing key is fine. Refuses any key outside the
    throwaway lrm-test keys under Software, so no other key is touched."""
    if not subkey.startswith(TEST_KEYS):
        raise AssertionError(f"refusing to delete {subkey}")
    if not key_exists(subkey):
        return
    for child in subkey_names(subkey):
        delete_test_key(subkey + "\\" + child)
    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)


def link_lines(output):
    """The lines of a run's output that talk about the link type, stripped. Shortcut paths are not matched."""
    return [line.strip() for line in output.splitlines() if "the link" in line.lower()]


def same(a, b):
    """True when two paths name the same file or folder. On Windows realpath gives each existing path its long form,
    so a path in 8.3 short form (as the runner's temporary folder is) and the long form a shortcut reads back match."""
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def short_form(path):
    """The 8.3 short form of an existing path, or the path itself when Windows gives it no short name."""
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, len(buffer))
    return buffer.value if length else str(path)


def with_path(env, path):
    """A copy of env with PATH set to `path`. Other spellings of PATH are removed first."""
    changed = {key: value for key, value in env.items() if key.upper() != "PATH"}
    changed["PATH"] = path
    return changed


def fits(char, code_page):
    """True when the code page can store the character."""
    try:
        char.encode(code_page)
    except UnicodeEncodeError:
        return False
    return True


def real_shell_folders_allowed(environ, platform):
    """True only on the GitHub-hosted Windows runner, with the opt-in that CI sets. Only then may
    tests/test_installer_e2e.py run the real install.cmd with its real Start menu and Desktop lookups."""
    return (
        platform == "win32"
        and environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
        and environ.get("LRM_REAL_SHELL_FOLDERS") == "1"
    )


class InstallerTest(unittest.TestCase):
    def setUp(self):
        self.programs = tempfile.TemporaryDirectory()
        self.addCleanup(self.programs.cleanup)
        self.desktop = tempfile.TemporaryDirectory()
        self.addCleanup(self.desktop.cleanup)
        self.elsewhere = self.temp_folder()
        self.env = {key: value for key, value in os.environ.items() if key.upper() != DROPPED}
        self.env["LRM_TEST_PROGRAMS"] = self.programs.name
        self.env["LRM_TEST_DESKTOP"] = self.desktop.name
        # The link type goes to a throwaway key under Software, never to the real Classes key. Each run has its own.
        self.link_root = TEST_KEYS + uuid.uuid4().hex
        self.env["LRM_TEST_CLASSES"] = "HKCU:\\" + self.link_root
        self.addCleanup(delete_test_key, self.link_root)

    def tearDown(self):
        # tearDown runs before the cleanups registered in setUp, so both folders still exist here.
        for folder in (self.programs.name, self.desktop.name):
            self.assertEqual(os.listdir(folder), [], f"a test wrote to {folder}")

    def temp_folder(self):
        """A new temporary folder, deleted after the test."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return folder.name

    def new_project(self, line_ending=None):
        """A new project folder with a copy of install.cmd. Returns the copy's path."""
        return make_project(Path(self.temp_folder(), "project"), line_ending)

    def clear_stand_ins(self):
        """Remove everything a test left in the two stand-in folders."""
        for folder in (self.programs.name, self.desktop.name):
            for entry in os.listdir(folder):
                path = os.path.join(folder, entry)
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path)
                else:
                    os.remove(path)

    def link_key(self):
        """The link key of this test, as winreg names it (no HKCU: prefix)."""
        return self.link_root + "\\" + LINK_NAME

    def assert_link_registered(self, installer, monitor_cmd=None):
        """The link key of this test runs monitor.cmd with --no-browser, and its command has no %1. monitor_cmd is the
        monitor.cmd path the command must name; by default it is the copy's own monitor.cmd."""
        if monitor_cmd is None:
            monitor_cmd = f"{installer.parent}\\monitor.cmd"
        default, protocol, kind, command = read_link(self.link_key())
        self.assertEqual(default, "URL:Live Resource Monitor")
        self.assertEqual(protocol, "")
        self.assertEqual(kind, winreg.REG_SZ)
        system_root = os.environ["SystemRoot"]
        expected = f'"{system_root}\\System32\\cmd.exe" /d /v:off /c ""{monitor_cmd}" --no-browser"'
        self.assertEqual(command, expected)
        self.assertNotIn("%1", command)
        self.assertEqual(subkey_names(self.link_key()), ["shell"])
        self.assertEqual(subkey_names(self.link_key() + "\\shell"), ["open"])
        self.assertEqual(subkey_names(self.link_key() + "\\shell\\open"), ["command"])

    def test_create_makes_the_shortcut(self):
        installer = self.new_project()
        folder = self.temp_folder()
        code, output = run(installer, f'/dir "{folder}"', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        self.assertIn("Created", output)
        self.assertEqual(os.listdir(folder), [NAME])
        target, workdir, arguments, description, style = read_shortcut(Path(folder, NAME))
        self.assertTrue(same(target, installer.parent / "monitor.cmd"), target)
        self.assertTrue(same(workdir, installer.parent), workdir)
        self.assertFalse(workdir.endswith("\\"), workdir)
        self.assertEqual(arguments, "")
        self.assertEqual(description, "Starts the Live Resource Monitor")
        self.assertEqual(style, "1")

    def test_second_run_replaces_the_shortcut(self):
        installer = self.new_project()
        folder = self.temp_folder()
        for _ in range(2):
            code, output = run(installer, f'/dir "{folder}"', self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            self.assertIn("Created", output)
        self.assertEqual(os.listdir(folder), [NAME])
        target = read_shortcut(Path(folder, NAME))[0]
        self.assertTrue(same(target, installer.parent / "monitor.cmd"), target)

    def test_remove_then_remove_again(self):
        installer = self.new_project()
        folder = self.temp_folder()
        code, output = run(installer, f'/dir "{folder}"', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        code, output = run(installer, f'/dir "{folder}" /remove', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        self.assertIn("Removed", output)
        self.assertEqual(os.listdir(folder), [])
        code, output = run(installer, f'/dir "{folder}" /remove', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        self.assertIn("No shortcut to remove.", output)

    def test_remove_keeps_other_files(self):
        installer = self.new_project()
        folder = self.temp_folder()
        other = {"keep.txt": b"keep this text\r\n", "Other.lnk": b"not a shortcut made here"}
        for name, data in other.items():
            Path(folder, name).write_bytes(data)
        code, output = run(installer, f'/dir "{folder}"', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        code, output = run(installer, f'/dir "{folder}" /remove', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        self.assertEqual(sorted(os.listdir(folder)), sorted(other))
        for name, data in other.items():
            self.assertEqual(Path(folder, name).read_bytes(), data, name)

    def test_project_folder_with_spaces_and_symbols(self):
        # The folder name has a "!" too: the registered command must keep the path exactly (the link runs with /v:off).
        installer = make_project(Path(self.temp_folder(), "a b & (c) !x"))
        try:
            for _ in range(2):
                code, output = run(installer, "", self.elsewhere, self.env)
                self.assertEqual(code, 0, output)
            self.assertEqual(os.listdir(self.programs.name), [NAME])
            target, workdir = read_shortcut(Path(self.programs.name, NAME))[:2]
            self.assertTrue(same(target, installer.parent / "monitor.cmd"), target)
            self.assertTrue(same(workdir, installer.parent), workdir)
            self.assert_link_registered(installer)
        finally:
            self.clear_stand_ins()

    def test_unknown_option_exits_2(self):
        installer = self.new_project()
        folder = self.temp_folder()
        code, output = run(installer, f'/dir "{folder}" /nosuch', self.elsewhere, self.env)
        self.assertEqual(code, 2, output)
        self.assertIn("/nosuch", output)
        self.assertIn(USAGE, output)
        self.assertEqual(os.listdir(folder), [])

    def test_dir_without_folder_exits_2(self):
        installer = self.new_project()
        # No /dir folder was given, so the folder the run starts in must stay empty too.
        folder = self.temp_folder()
        code, output = run(installer, "/dir", folder, self.env)
        self.assertEqual(code, 2, output)
        self.assertEqual(os.listdir(folder), [])

    def test_missing_dir_folder_exits_1(self):
        installer = self.new_project()
        folder = Path(self.temp_folder(), "no-such-folder")
        code, output = run(installer, f'/dir "{folder}"', self.elsewhere, self.env)
        self.assertEqual(code, 1, output)
        self.assertIn("Could not write or remove the shortcut", output)
        self.assertFalse(folder.exists())

    def test_empty_dir_value_exits_1(self):
        installer = self.new_project()
        # The run folder is the working folder, so a shortcut made there would show up.
        folder = self.temp_folder()
        code, output = run(installer, '/dir ""', folder, self.env)
        self.assertEqual(code, 1, output)
        self.assertEqual(os.listdir(folder), [])

    def test_options_in_any_case(self):
        installer = self.new_project()
        folder = self.temp_folder()
        code, output = run(installer, f'/DIR "{folder}"', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        self.assertEqual(os.listdir(folder), [NAME])
        code, output = run(installer, f'/Dir "{folder}" /REMOVE', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        self.assertEqual(os.listdir(folder), [])

    def test_no_python_exits_3(self):
        installer = self.new_project()
        folder = self.temp_folder()
        # PowerShell is on PATH but Python is not, so a lost exit 3 would make the shortcut and fail here.
        env = with_path(self.env, SYSTEM32 + ";" + POWERSHELL_DIR)
        code, output = run(installer, f'/dir "{folder}"', self.elsewhere, env)
        self.assertEqual(code, 3, output)
        self.assertIn("Python 3.11 or newer was not found", output)
        self.assertEqual(os.listdir(folder), [])

    def test_failing_version_check_exits_3(self):
        installer = self.new_project()
        folder = self.temp_folder()
        stub = self.temp_folder()
        Path(stub, "python.cmd").write_text("@exit /b 1\n", encoding="utf-8")
        env = with_path(self.env, stub + ";" + SYSTEM32 + ";" + POWERSHELL_DIR)
        code, output = run(installer, f'/dir "{folder}"', self.elsewhere, env)
        self.assertEqual(code, 3, output)
        self.assertIn("Python 3.11 or newer was not found", output)
        self.assertEqual(os.listdir(folder), [])

    def test_python_is_used_without_py(self):
        installer = self.new_project()
        folder = self.temp_folder()
        stub = self.temp_folder()
        Path(stub, "python.cmd").write_text(
            "@echo off\n"
            'echo %*>> "%~dp0args.txt"\n'
            f'"{sys.executable}" %*\n'
            "exit /b %errorlevel%\n",
            encoding="utf-8",
        )
        env = with_path(self.env, stub + ";" + SYSTEM32 + ";" + POWERSHELL_DIR)
        code, output = run(installer, f'/dir "{folder}"', self.elsewhere, env)
        self.assertEqual(code, 0, output)
        self.assertEqual(os.listdir(folder), [NAME])
        recorded = Path(stub, "args.txt").read_text(encoding="utf-8").splitlines()
        self.assertTrue(recorded and recorded[0].startswith("-c"), recorded)

    def test_lf_and_crlf_copies_work(self):
        for ending in ("\n", "\r\n"):
            with self.subTest(line_ending=repr(ending)):
                installer = self.new_project(ending)
                self.assertEqual(b"\r\n" in installer.read_bytes(), ending == "\r\n")
                folder = self.temp_folder()
                code, output = run(installer, f'/dir "{folder}"', self.elsewhere, self.env)
                self.assertEqual(code, 0, output)
                self.assertEqual(os.listdir(folder), [NAME])
                code, output = run(installer, f'/dir "{folder}"', self.elsewhere, self.env)
                self.assertEqual(code, 0, output)
                self.assertEqual(os.listdir(folder), [NAME])
                code, output = run(installer, f'/dir "{folder}" /remove', self.elsewhere, self.env)
                self.assertEqual(code, 0, output)
                self.assertEqual(os.listdir(folder), [])
                code, output = run(installer, "/dir", self.elsewhere, self.env)
                self.assertEqual(code, 2, output)
                code, output = run(installer, f'/dir "{folder}" /nosuch', self.elsewhere, self.env)
                self.assertEqual(code, 2, output)

    def test_help_prints_usage_without_python(self):
        # Neither Python nor PowerShell is on PATH, so /? must print the usage before any of them is needed.
        for ending in ("\n", "\r\n"):
            with self.subTest(line_ending=repr(ending)):
                installer = self.new_project(ending)
                code, output = run(installer, "/?", self.elsewhere, with_path(self.env, SYSTEM32))
                self.assertEqual(code, 0, output)
                self.assertIn(USAGE, output)
                self.assertNotIn("Python", output)

    def test_drive_root_keeps_its_backslash(self):
        # A working folder at a drive root is "X:\", and only a longer folder loses its last backslash. The copy's
        # home is set to the drive of its own temporary folder, so this runs on any PC without subst.
        project = Path(self.temp_folder(), "project")
        drive = os.path.splitdrive(str(project))[0]
        self.assertTrue(len(drive) == 2 and drive[1] == ":", str(project))
        installer = make_project(project, home=f"{drive}\\")
        try:
            code, output = run(installer, "", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            target, workdir = read_shortcut(Path(self.programs.name, NAME))[:2]
            self.assertEqual(workdir, f"{drive}\\")
            self.assertEqual(target, f"{drive}\\monitor.cmd")
            self.assert_link_registered(installer, f"{drive}\\monitor.cmd")
        finally:
            self.clear_stand_ins()

    def test_default_run_makes_only_the_programs_shortcut(self):
        installer = self.new_project()
        try:
            code, output = run(installer, "", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            self.assertIn("Created", output)
            self.assertEqual(os.listdir(self.programs.name), [NAME])
            self.assertEqual(os.listdir(self.desktop.name), [])
            target, workdir = read_shortcut(Path(self.programs.name, NAME))[:2]
            self.assertTrue(same(target, installer.parent / "monitor.cmd"), target)
            self.assertTrue(same(workdir, installer.parent), workdir)
            self.assert_link_registered(installer)
        finally:
            self.clear_stand_ins()

    def test_desktop_option_makes_both_shortcuts(self):
        installer = self.new_project()
        try:
            code, output = run(installer, "/desktop", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            self.assertEqual(output.count("Created"), 2, output)
            for folder in (self.programs.name, self.desktop.name):
                self.assertEqual(os.listdir(folder), [NAME])
                target = read_shortcut(Path(folder, NAME))[0]
                self.assertTrue(same(target, installer.parent / "monitor.cmd"), target)
        finally:
            self.clear_stand_ins()

    def test_remove_removes_both_then_says_none(self):
        installer = self.new_project()
        try:
            code, output = run(installer, "/desktop", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            self.assert_link_registered(installer)
            code, output = run(installer, "/remove", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            removed = [line for line in output.splitlines() if line.startswith("Removed ") and NAME in line]
            self.assertEqual(len(removed), 2, output)
            self.assertIn(LINK_REMOVED, output)
            self.assertFalse(key_exists(self.link_key()))
            self.assertEqual(os.listdir(self.programs.name), [])
            self.assertEqual(os.listdir(self.desktop.name), [])
            code, output = run(installer, "/remove", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            self.assertIn("No shortcut to remove.", output)
        finally:
            self.clear_stand_ins()

    def test_partial_create_names_the_failed_folder(self):
        installer = self.new_project()
        missing = Path(self.temp_folder(), "no-such-desktop")
        env = {**self.env, "LRM_TEST_DESKTOP": str(missing)}
        try:
            code, output = run(installer, "/desktop", self.elsewhere, env)
            self.assertEqual(code, 1, output)
            failed = str(Path(missing, NAME))
            made = str(Path(self.programs.name, NAME))
            self.assertIn(f"Could not write or remove the shortcut in {failed}", output)
            self.assertIn(f"Already made in this run: {made}", output)
            self.assertIn("ANSI code page", output)
            self.assertEqual(os.listdir(self.programs.name), [NAME])
            self.assertFalse(missing.exists())
        finally:
            self.clear_stand_ins()

    def test_partial_remove_names_the_failed_file(self):
        installer = self.new_project()
        try:
            code, output = run(installer, "/desktop", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            programs_lnk = Path(self.programs.name, NAME)
            desktop_lnk = Path(self.desktop.name, NAME)
            # A file held open without delete sharing cannot be deleted, so Remove-Item fails on the Desktop shortcut
            # with a sharing violation. The Start menu shortcut is removed first and is listed as removed.
            with open(desktop_lnk, "rb"):
                code, output = run(installer, "/remove", self.elsewhere, self.env)
                self.assertEqual(code, 1, output)
                self.assertIn(f"Could not write or remove the shortcut in {desktop_lnk}", output)
                self.assertIn(f"Already removed in this run: {programs_lnk}", output)
                self.assertFalse(programs_lnk.exists())
            self.assertTrue(desktop_lnk.exists())
        finally:
            self.clear_stand_ins()

    def test_guard_refuses_the_real_installer(self):
        # Each call must be refused before anything runs. The arguments are only /? so that a loosened guard
        # could not write anything.
        with self.assertRaises(AssertionError):
            check_copy(INSTALLER)
        with self.assertRaises(AssertionError):
            run(INSTALLER, "/?", self.elsewhere, self.env)
        copy = Path(self.temp_folder(), "install.cmd")
        copy.write_bytes(INSTALLER.read_bytes())
        with self.assertRaises(AssertionError):
            run(copy, "/?", self.elsewhere, self.env)

    def test_real_shell_folders_only_on_the_github_hosted_runner(self):
        gate_keys = ("RUNNER_ENVIRONMENT", "LRM_REAL_SHELL_FOLDERS", "GITHUB_ACTIONS")
        local_env = {key: value for key, value in os.environ.items() if key not in gate_keys}
        github = {"RUNNER_ENVIRONMENT": "github-hosted", "LRM_REAL_SHELL_FOLDERS": "1"}
        self_hosted = {"RUNNER_ENVIRONMENT": "self-hosted", "LRM_REAL_SHELL_FOLDERS": "1"}
        self.assertFalse(real_shell_folders_allowed(local_env, "win32"))
        self.assertFalse(real_shell_folders_allowed({"GITHUB_ACTIONS": "true"}, "win32"))
        self.assertFalse(real_shell_folders_allowed(self_hosted, "win32"))
        self.assertFalse(real_shell_folders_allowed({"RUNNER_ENVIRONMENT": "github-hosted"}, "win32"))
        self.assertFalse(real_shell_folders_allowed(github, "linux"))
        self.assertTrue(real_shell_folders_allowed(github, "win32"))

    def test_accented_letter_in_project_folder(self):
        code_page = "cp%d" % ctypes.windll.kernel32.GetACP()
        if not fits("é", code_page):
            self.skipTest(f"the code page {code_page} cannot store the letter e-acute")
        installer = make_project(Path(self.temp_folder(), "café proj"))
        folder = self.temp_folder()
        code, output = run(installer, f'/dir "{folder}"', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        self.assertEqual(os.listdir(folder), [NAME])
        target = read_shortcut(Path(folder, NAME))[0]
        self.assertTrue(same(target, installer.parent / "monitor.cmd"), target)

    def test_unstorable_character_exits_1(self):
        code_page = "cp%d" % ctypes.windll.kernel32.GetACP()
        unstorable = [
            char for char in ("Ж", "Ω", "中", "あ") if not fits(char, code_page)
        ]
        if not unstorable:
            self.skipTest(f"every tried character fits code page {code_page}")
        installer = make_project(Path(self.temp_folder(), "lrm" + unstorable[0]))
        folder = self.temp_folder()
        code, output = run(installer, f'/dir "{folder}"', self.elsewhere, self.env)
        self.assertEqual(code, 1, output)
        self.assertIn("Could not write or remove the shortcut", output)
        self.assertEqual(os.listdir(folder), [])

    def test_moved_copy_removes_by_name(self):
        parent = self.temp_folder()
        first = make_project(Path(parent, "first"))
        folder = self.temp_folder()
        code, output = run(first, f'/dir "{folder}"', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        second = Path(parent, "second")
        os.rename(first.parent, second)
        code, output = run(second / "install.cmd", f'/dir "{folder}" /remove', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        self.assertIn("Removed", output)
        self.assertEqual(os.listdir(folder), [])

    def test_install_registers_the_link(self):
        installer = self.new_project()
        try:
            code, output = run(installer, "", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            self.assertIn(LINK_REGISTERED, [line.strip() for line in output.splitlines()])
            self.assert_link_registered(installer)
        finally:
            self.clear_stand_ins()

    def test_second_install_overwrites_the_link(self):
        installer = self.new_project()
        try:
            code, output = run(installer, "", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            first = read_link(self.link_key())
            command_key = self.link_key() + "\\shell\\open\\command"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, command_key, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "stale")
            self.assertEqual(read_link(self.link_key())[3], "stale")
            code, output = run(installer, "", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            self.assertIn(LINK_REGISTERED, [line.strip() for line in output.splitlines()])
            self.assertEqual(read_link(self.link_key()), first)
            self.assertEqual(subkey_names(self.link_key()), ["shell"])
        finally:
            self.clear_stand_ins()

    def test_remove_deletes_the_link(self):
        installer = self.new_project()
        try:
            code, output = run(installer, "", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            self.assertTrue(key_exists(self.link_key()))
            code, output = run(installer, "/remove", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            self.assertIn(LINK_REMOVED, [line.strip() for line in output.splitlines()])
            self.assertFalse(key_exists(self.link_key()))
            self.assertEqual(os.listdir(self.programs.name), [])
        finally:
            self.clear_stand_ins()

    def test_remove_without_the_link_says_nothing_about_it(self):
        installer = self.new_project()
        code, output = run(installer, "/remove", self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        self.assertIn("No shortcut to remove.", output)
        self.assertNotIn("link", output.lower())
        self.assertFalse(key_exists(self.link_key()))

    def test_link_that_cannot_be_written_exits_1(self):
        installer = self.new_project()
        env = dict(self.env)
        # A registry key name longer than 255 characters cannot be created, so the link cannot be written.
        env["LRM_TEST_CLASSES"] = "HKCU:\\" + self.link_root + "\\" + "x" * 300
        try:
            code, output = run(installer, "", self.elsewhere, env)
            self.assertEqual(code, 1, output)
            self.assertIn("Could not write or remove the link live-resource-monitor:start", output)
            self.assertNotIn(LINK_REGISTERED, output)
        finally:
            self.clear_stand_ins()

    def test_link_failure_lists_the_shortcut_already_made(self):
        installer = self.new_project()
        env = dict(self.env)
        env["LRM_TEST_CLASSES"] = "HKCU:\\" + self.link_root + "\\" + "x" * 300
        try:
            code, output = run(installer, "", self.elsewhere, env)
            self.assertEqual(code, 1, output)
            self.assertIn(f"Already made in this run: {Path(self.programs.name, NAME)}", output)
            self.assertEqual(os.listdir(self.programs.name), [NAME])
        finally:
            self.clear_stand_ins()

    def test_dir_does_not_touch_the_link(self):
        installer = self.new_project()
        folder = self.temp_folder()
        code, output = run(installer, f'/dir "{folder}"', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        self.assertEqual(link_lines(output), [DIR_LINK_LINE])
        self.assertFalse(key_exists(self.link_key()))
        code, output = run(installer, f'/dir "{folder}" /remove', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        self.assertEqual(link_lines(output), [DIR_LINK_LINE])
        self.assertFalse(key_exists(self.link_key()))
        self.assertEqual(os.listdir(folder), [])

    def test_dir_leaves_an_existing_link_alone(self):
        installer = self.new_project()
        folder = self.temp_folder()
        try:
            code, output = run(installer, "", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
        finally:
            self.clear_stand_ins()
        before = read_link(self.link_key())
        code, output = run(installer, f'/dir "{folder}"', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        self.assertEqual(link_lines(output), [DIR_LINK_LINE])
        self.assertEqual(read_link(self.link_key()), before)
        code, output = run(installer, f'/dir "{folder}" /remove', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        self.assertNotIn(LINK_REMOVED, output)
        self.assertEqual(link_lines(output), [DIR_LINK_LINE])
        self.assertEqual(read_link(self.link_key()), before)
        self.assertEqual(os.listdir(folder), [])

    def test_remove_leaves_another_copys_link(self):
        installer = self.new_project()
        other = str(Path(self.temp_folder(), "other copy", "monitor.cmd"))
        command = f'"{os.environ["SystemRoot"]}\\System32\\cmd.exe" /d /c ""{other}" --no-browser"'
        # Written with winreg as another copy would register it: once with its command, once with no command.
        for label, value in (("another copy's command", command), ("no command", None)):
            with self.subTest(label):
                write_link_key(self.link_key(), value)
                try:
                    code, output = run(installer, "/remove", self.elsewhere, self.env)
                    self.assertEqual(code, 0, output)
                    self.assertIn(OTHER_COPY_LINE, [line.strip() for line in output.splitlines()])
                    self.assertNotIn(LINK_REMOVED, output)
                    self.assertTrue(key_exists(self.link_key()), output)
                    if value is not None:
                        self.assertEqual(read_link(self.link_key())[3], command)
                finally:
                    self.clear_stand_ins()
                    delete_test_key(self.link_key())

    def test_remove_removes_this_copys_link_whatever_the_letter_case(self):
        # Windows paths ignore case, and install.cmd compares the stored command with -eq, which ignores case too.
        # Here the stored command has this copy's folder path in upper case, so /remove must still delete the link.
        installer = self.new_project()
        try:
            code, output = run(installer, "", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            self.assert_link_registered(installer)
            command = read_link(self.link_key())[3]
            folder = f"{installer.parent}\\"
            upper = command.replace(folder, folder.upper())
            self.assertNotEqual(upper, command)
            self.assertEqual(upper.lower(), command.lower())
            command_key = self.link_key() + "\\shell\\open\\command"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, command_key, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, upper)
            self.assertEqual(read_link(self.link_key())[3], upper)
            code, output = run(installer, "/remove", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            self.assertIn(LINK_REMOVED, [line.strip() for line in output.splitlines()])
            self.assertNotIn(OTHER_COPY_LINE, output)
            self.assertFalse(key_exists(self.link_key()), output)
            self.assertEqual(os.listdir(self.programs.name), [])
        finally:
            self.clear_stand_ins()

    def test_bang_in_the_folder_survives_delayed_expansion(self):
        # cmd.exe runs with delayed expansion on, as /v:on or a user's setting would. install.cmd must turn it off
        # (setlocal DisableDelayedExpansion), or the "!" in the folder path is lost from LRM_HOME.
        # The parent is given in its 8.3 short form when Windows has one, as the runner's temporary folder is.
        # The shortcut reads back the long form, so the paths are compared with same(), which resolves both.
        parent = Path(self.temp_folder(), "lrm-long-folder-name")
        parent.mkdir()
        installer = make_project(Path(short_form(parent), "a!b"))
        try:
            code, output = run(installer, "", self.elsewhere, self.env, delayed=True)
            self.assertEqual(code, 0, output)
            target, workdir = read_shortcut(Path(self.programs.name, NAME))[:2]
            self.assertIn("a!b", target)
            self.assertTrue(same(target, installer.parent / "monitor.cmd"), target)
            self.assertTrue(same(workdir, installer.parent), workdir)
            self.assert_link_registered(installer)
        finally:
            self.clear_stand_ins()

    def test_text_has_no_elevation_or_policy_words(self):
        # Reads the shipped file as it is; the file is never run.
        text = INSTALLER.read_bytes().decode("ascii").lower()
        for word in ("runas", "-verb", "bypass", ".ps1", "goto"):
            with self.subTest(word=word):
                self.assertNotIn(word, text)

    def test_planted_command_files_are_not_run(self):
        installer = self.new_project()
        folder = self.temp_folder()
        planted = self.temp_folder()
        for name in ("powershell", "py", "python", "where"):
            Path(planted, name + ".cmd").write_text(f"@echo PLANTED-{name}\n@exit /b 0\n", encoding="utf-8")
        # A good py.cmd on PATH, so the test does not depend on a py launcher being installed. It records
        # its arguments in stub\args.txt and runs this test's Python without the -3 of `py -3`.
        stub = self.temp_folder()
        Path(stub, "py.cmd").write_text(
            "@echo off\n"
            'echo %*>> "%~dp0args.txt"\n'
            f'"{sys.executable}" %2 %3 %4 %5 %6 %7 %8 %9\n'
            "exit /b %errorlevel%\n",
            encoding="utf-8",
        )
        env = with_path(self.env, stub + ";" + SYSTEM32 + ";" + POWERSHELL_DIR)
        code, output = run(installer, f'/dir "{folder}"', planted, env)
        self.assertEqual(code, 0, output)
        self.assertNotIn("PLANTED", output)
        self.assertEqual(os.listdir(folder), [NAME])
        target = read_shortcut(Path(folder, NAME))[0]
        self.assertTrue(same(target, installer.parent / "monitor.cmd"), target)
        recorded = Path(stub, "args.txt").read_text(encoding="utf-8").splitlines()
        self.assertTrue(recorded and recorded[0].startswith("-3 -c"), recorded)

    def test_py_command_in_the_current_folder_without_py_on_path(self):
        installer = self.new_project()
        folder = self.temp_folder()
        run_folder = self.temp_folder()
        Path(run_folder, "py.cmd").write_text("@echo PLANTED-py\n@exit /b 0\n", encoding="utf-8")
        # Python is on PATH, py is not: the planted py.cmd in the run folder must not be taken for py.
        stub = self.temp_folder()
        Path(stub, "python.cmd").write_text(
            "@echo off\n"
            'echo %*>> "%~dp0args.txt"\n'
            f'"{sys.executable}" %*\n'
            "exit /b %errorlevel%\n",
            encoding="utf-8",
        )
        env = with_path(self.env, stub + ";" + SYSTEM32 + ";" + POWERSHELL_DIR)
        code, output = run(installer, f'/dir "{folder}"', run_folder, env)
        self.assertEqual(code, 0, output)
        self.assertNotIn("PLANTED", output)
        self.assertEqual(os.listdir(folder), [NAME])
        target = read_shortcut(Path(folder, NAME))[0]
        self.assertTrue(same(target, installer.parent / "monitor.cmd"), target)
        recorded = Path(stub, "args.txt").read_text(encoding="utf-8").splitlines()
        self.assertTrue(recorded and recorded[0].startswith("-c"), recorded)
