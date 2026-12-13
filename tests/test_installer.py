"""Tests for install.cmd, the Windows installer in the project root. Run from the project root:

    python -m pytest tests/test_installer.py -v

Each test runs a copy of install.cmd from a temporary project folder, never the real file. In every copy the two
Windows folder lookups point at two temporary stand-in folders. A run with /dir writes only to the folder given, and
the test checks that both stand-ins stay empty. A run without /dir writes to the stand-ins, so the test checks their
exact contents and clears them. The copy's monitor.cmd is a stub that is never started. The real install.cmd is run
only by tests/test_installer_e2e.py, and only on the GitHub-hosted runner.
"""

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

if sys.platform != "win32":
    raise unittest.SkipTest("needs Windows: install.cmd is a Windows command file that makes Windows shortcuts")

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
SHORTCUT_READ = (
    "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LRM_LNK); "
    "$text=($s.TargetPath,$s.WorkingDirectory,$s.Arguments,$s.Description,$s.WindowStyle) -join [char]10; "
    "[IO.File]::WriteAllText($env:LRM_OUT, $text, (New-Object Text.UTF8Encoding $false))"
)


def installer_text(line_ending=None):
    """The text of install.cmd with its two Windows folder lookups replaced by the test folders.
    With line_ending, every line ending is that one."""
    text = INSTALLER.read_bytes().decode("ascii")
    assert text.count(PROGRAMS_LOOKUP) == 1, "install.cmd must have exactly one Start menu lookup"
    assert text.count(DESKTOP_LOOKUP) == 1, "install.cmd must have exactly one Desktop lookup"
    text = text.replace(PROGRAMS_LOOKUP, PROGRAMS_VAR).replace(DESKTOP_LOOKUP, DESKTOP_VAR)
    assert PROGRAMS_LOOKUP not in text and DESKTOP_LOOKUP not in text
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
    """Refuse to run the real install.cmd, or a copy whose two folder lookups were not replaced."""
    path = Path(script)
    if path.resolve() == INSTALLER.resolve():
        raise AssertionError("no test runs the real install.cmd")
    text = path.read_bytes().decode("ascii")
    if PROGRAMS_VAR not in text or DESKTOP_VAR not in text:
        raise AssertionError(f"{path} does not use both test folders")
    if PROGRAMS_LOOKUP in text or DESKTOP_LOOKUP in text:
        raise AssertionError(f"{path} still has a real Windows folder lookup")


def run_script(script, args, cwd, env):
    """Run `script args` through cmd.exe, as a typed command does. Returns (return code, output).
    Nothing is checked here: the caller decides what may run."""
    command = f'"{CMD}" /d /s /c ""{script}" {args}"'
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


def run(script, args, cwd, env):
    """Run a test copy of install.cmd through run_script. The args may or may not include /dir, but the script
    must pass check_copy, so the real install.cmd never runs here. A run that starts the stub monitor.cmd fails."""
    check_copy(script)
    code, output = run_script(script, args, cwd, env)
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


def same(a, b):
    """True when two paths name the same file or folder. Temporary folders may use 8.3 short names."""
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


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
        installer = make_project(Path(self.temp_folder(), "a b & (c)"))
        folder = self.temp_folder()
        for _ in range(2):
            code, output = run(installer, f'/dir "{folder}"', self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
        self.assertEqual(os.listdir(folder), [NAME])
        target, workdir = read_shortcut(Path(folder, NAME))[:2]
        self.assertTrue(same(target, installer.parent / "monitor.cmd"), target)
        self.assertTrue(same(workdir, installer.parent), workdir)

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
        folder = self.temp_folder()
        code, output = run(installer, f'/dir "{folder}"', self.elsewhere, self.env)
        self.assertEqual(code, 0, output)
        target, workdir = read_shortcut(Path(folder, NAME))[:2]
        self.assertEqual(workdir, f"{drive}\\")
        self.assertEqual(target, f"{drive}\\monitor.cmd")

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
            code, output = run(installer, "/remove", self.elsewhere, self.env)
            self.assertEqual(code, 0, output)
            self.assertEqual(output.count("Removed "), 2, output)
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
