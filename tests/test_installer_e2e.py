"""End-to-end tests for install.cmd. They run the real repository file with its real Start menu and Desktop
folders, so they run only on the GitHub-hosted Windows runner, where CI sets LRM_REAL_SHELL_FOLDERS=1 (see
real_shell_folders_allowed in tests/test_installer.py). Anywhere else the whole module is skipped:

    python -m pytest tests/test_installer_e2e.py -v -rs

Each test removes only the "Live Resource Monitor.lnk" files it made. A test that finds such a shortcut already
there before it starts fails and leaves it alone. The tests also register the link type live-resource-monitor
(under HKCU in Software\\Classes, written by install.cmd on every run without /dir) and remove it again; a test that
finds that key already there fails and leaves it alone. A test that runs with /dir only checks that the key stays
absent. On the runner, a test whose precondition fails (port 8765 busy, no
free drive letter) fails rather than skips, because the runner is where that precondition must hold.
"""

import http.client
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

if sys.platform != "win32":
    raise unittest.SkipTest("needs Windows: this module runs the real install.cmd, which makes Windows shortcuts")

import winreg  # noqa: E402 - imported after the Windows skip
from tests import test_installer as local  # noqa: E402 - imported after the Windows check, so other systems skip

if not local.real_shell_folders_allowed(os.environ, sys.platform):
    raise unittest.SkipTest(
        "needs the GitHub-hosted Windows runner: CI sets RUNNER_ENVIRONMENT=github-hosted and LRM_REAL_SHELL_FOLDERS=1"
    )

INSTALLER = local.INSTALLER
ROOT = local.ROOT
NAME = local.NAME
POWERSHELL = local.POWERSHELL
TASKKILL = local.TASKKILL
SUBST = os.path.join(local.SYSTEM32, "subst.exe")
REG = os.path.join(local.SYSTEM32, "reg.exe")
MONITOR_CMD = str(ROOT / "monitor.cmd")
PORT = 8765
URL = f"http://127.0.0.1:{PORT}/"
ORIGIN = f"http://127.0.0.1:{PORT}"
LINK_KEY = "Software\\Classes\\" + local.LINK_NAME  # the link type install.cmd registers under HKCU
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def real_env():
    """The environment for a run of the real install.cmd. The file sets its own NoDefault... variable."""
    return {key: value for key, value in os.environ.items() if key.upper() != local.DROPPED}


def ps_text(script, extra_env=None):
    """Run PowerShell `script`, which sets $r, and return $r as text. PowerShell writes it to a UTF-8 file,
    not to its console, whose output is in the OEM code page."""
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder, "result.txt")
        full = script + "; [IO.File]::WriteAllText($env:LRM_OUT, [string]$r, (New-Object Text.UTF8Encoding $false))"
        proc = subprocess.run(
            [POWERSHELL, "-NoProfile", "-Command", full],
            env={**real_env(), "LRM_OUT": str(out), **(extra_env or {})},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        if proc.returncode != 0:
            raise AssertionError(proc.stderr)
        return out.read_text(encoding="utf-8")


def ps_run(script, extra_env):
    """Run a PowerShell command that needs only environment values, and fail on an error."""
    proc = subprocess.run(
        [POWERSHELL, "-NoProfile", "-Command", script],
        env={**real_env(), **extra_env},
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)


def shell_folder(name):
    """The real path of a Windows shell folder, such as Programs or Desktop."""
    return Path(ps_text(f"$r=[Environment]::GetFolderPath('{name}')").strip())


def process_table():
    """Every process running now, as {process id: (parent process id, start time, is a cmd.exe whose command
    line names this repo's monitor.cmd)}.
    The table is read once from Win32_Process. The PowerShell that reads it is in the table too."""
    text = ps_text(
        "$r=(Get-CimInstance Win32_Process | ForEach-Object { $f=0; "
        "if($_.Name -ieq 'cmd.exe' -and $_.CommandLine -and $_.CommandLine.IndexOf($env:LRM_MONITOR_CMD, "
        "[StringComparison]::OrdinalIgnoreCase) -ge 0){ $f=1 }; "
        "[string]$_.ProcessId + ' ' + [string]$_.ParentProcessId + ' ' + $_.CreationDate.ToString('o') + ' ' + $f }) "
        "-join [char]10",
        {"LRM_MONITOR_CMD": MONITOR_CMD},
    )
    table = {}
    for line in text.splitlines():
        fields = line.split(" ")
        if len(fields) == 4 and fields[0].isdigit():
            table[int(fields[0])] = (int(fields[1]), fields[2], fields[3] == "1")
    return table


def monitor_processes():
    """The monitor's processes running now, as a set of (process id, start time). They are each cmd.exe whose
    command line names this repo's monitor.cmd, and every process started under one: monitor.cmd runs
    `python -m live_resource_monitor`, and py.exe starts python.exe. The tree is built from the parent process ids.
    Other processes are not returned, even when their command line names live_resource_monitor (another session's
    monitor, a shell wrapper). This test process is left out."""
    table = process_table()
    tree = {pid for pid, (_, _, is_root) in table.items() if is_root}
    grew = True
    while grew:
        grew = False
        for pid, (ppid, _, _) in table.items():
            if pid not in tree and ppid in tree:
                tree.add(pid)
                grew = True
    return {(pid, table[pid][1]) for pid in tree if pid != os.getpid()}


def record_new(started, before):
    """`started` plus the monitor processes running now that were not running at the snapshot `before`."""
    return started | (monitor_processes() - before)


def stop_recorded(started):
    """Stop the recorded processes that are still running with the start time recorded for them, each with
    taskkill /T /F by its process id. This also reaches an orphan: a recorded python whose cmd.exe has exited is
    still stopped, because only the id and start time are compared, not the tree. A process that has exited, or
    whose id now belongs to another start time, is left alone. Other listeners and other processes are never
    touched. Calling it again does nothing new."""
    alive = {(pid, started_at) for pid, (_, started_at, _) in process_table().items()}
    for pid, _ in sorted(started & alive):
        subprocess.run([TASKKILL, "/T", "/F", "/PID", str(pid)], capture_output=True)


def port_open():
    with socket.socket() as sock:
        sock.settimeout(2)
        return sock.connect_ex(("127.0.0.1", PORT)) == 0


def answers_200():
    try:
        with NO_PROXY.open(URL, timeout=2) as reply:
            return reply.status == 200
    except (OSError, http.client.HTTPException):
        return False


def wait_until(check, seconds):
    """True when check() returns true within `seconds`, polled once a second."""
    deadline = time.monotonic() + seconds
    while True:
        if check():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(1)


def free_drive_letter():
    for letter in "ZYXWVUTSRQPONMLKJIHGFE":
        if not os.path.exists(f"{letter}:\\"):
            return letter
    return None


def remove_made(path):
    """Remove a shortcut that a test made. Refuses any file that is not named like the shortcut."""
    path = Path(path)
    if path.name != NAME:
        raise AssertionError(f"refusing to remove {path}")
    if path.exists():
        path.unlink()


def remove_link_key():
    """Delete the link type key with its subkeys. Only the one key in LINK_KEY is named, and only if it exists."""
    if local.key_exists(LINK_KEY):
        proc = subprocess.run([REG, "delete", f"HKCU\\{LINK_KEY}", "/f"], capture_output=True, text=True, timeout=60)
        if proc.returncode != 0 or local.key_exists(LINK_KEY):
            raise AssertionError(f"could not delete HKCU\\{LINK_KEY}: {proc.stdout}{proc.stderr}")


def post_stop():
    """The page's stop request: POST /stop with the page's Origin and Content-Length 0, and no body.
    Returns (status, body)."""
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    try:
        conn.request("POST", "/stop", headers={"Origin": ORIGIN, "Content-Length": "0"})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def alive(started):
    """The recorded monitor processes, as (process id, start time) pairs, that are still running."""
    running = {(pid, started_at) for pid, (_, started_at, _) in process_table().items()}
    return started & running


class RealInstallerTest(unittest.TestCase):
    def setUp(self):
        self.programs = shell_folder("Programs")
        self.desktop = shell_folder("Desktop")
        self.cwd = self.temp_folder()
        # E3 only: the monitor processes seen before its start, and the ones it started (see record and stop_started).
        self.before = None
        self.started = set()

    def temp_folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def claim(self, path):
        """Mark `path` as made by this test: fail if it existed before, else remove it at the end."""
        if path.exists():
            self.fail(f"{path} existed before the test; it was left alone")
        self.addCleanup(remove_made, path)
        return path

    def claim_link(self):
        """Mark the link type key as made by this test: fail if it existed before, else remove it at the end.
        Each test that runs install.cmd claims it before the first run, as it claims its shortcuts."""
        if local.key_exists(LINK_KEY):
            self.fail(f"HKCU\\{LINK_KEY} existed before the test; it was left alone")
        self.addCleanup(remove_link_key)

    def run_real(self, args):
        return local.run_script(INSTALLER, args, self.cwd, real_env())

    def record(self):
        """Note the monitor processes that have appeared since the snapshot taken before the start."""
        if self.before is not None:
            self.started = record_new(self.started, self.before)

    def stop_started(self):
        """Stop the monitor processes this test started. Safe to call more than once, and when nothing started."""
        self.record()
        stop_recorded(self.started)

    def test_e1_default_run_makes_the_start_menu_shortcut(self):
        lnk = self.claim(self.programs / NAME)
        self.claim_link()
        desktop_lnk = self.desktop / NAME
        desktop_before = desktop_lnk.exists()
        if not desktop_before:
            # A wrong Desktop write is removed here, so it cannot make E2 fail with "existed before the test".
            self.addCleanup(remove_made, desktop_lnk)
        code, output = self.run_real("")
        self.assertEqual(code, 0, output)
        self.assertTrue(lnk.exists(), output)
        target, workdir = local.read_shortcut(lnk)[:2]
        self.assertTrue(local.same(target, ROOT / "monitor.cmd"), target)
        self.assertTrue(local.same(workdir, ROOT), workdir)
        self.assertFalse(workdir.endswith("\\"), workdir)
        self.assertEqual(desktop_lnk.exists(), desktop_before)

    def test_e2_desktop_option_replaces_and_removes(self):
        start = self.claim(self.programs / NAME)
        desk = self.claim(self.desktop / NAME)
        self.claim_link()
        code, output = self.run_real("/desktop")
        self.assertEqual(code, 0, output)
        self.assertTrue(start.exists() and desk.exists(), output)
        code, output = self.run_real("/desktop")
        self.assertEqual(code, 0, output)
        self.assertEqual(output.count("Created"), 2, output)
        for lnk in (start, desk):
            target = local.read_shortcut(lnk)[0]
            self.assertTrue(local.same(target, ROOT / "monitor.cmd"), target)
        code, output = self.run_real("/remove")
        self.assertEqual(code, 0, output)
        removed = [line for line in output.splitlines() if line.startswith("Removed ") and NAME in line]
        self.assertEqual(len(removed), 2, output)
        self.assertIn(local.LINK_REMOVED, [line.strip() for line in output.splitlines()])
        self.assertFalse(start.exists() or desk.exists())
        code, output = self.run_real("/remove")
        self.assertEqual(code, 0, output)
        self.assertIn("No shortcut to remove.", output)

    def test_e3_the_shortcut_starts_the_monitor(self):
        if port_open():
            self.fail(f"port {PORT} is busy before the test starts: on the runner nothing else may listen on it")
        lnk = self.claim(self.programs / NAME)
        self.claim_link()
        # Registered before anything starts, so it runs even when the start or the wait fails.
        self.addCleanup(self.stop_started)
        code, output = self.run_real("")
        self.assertEqual(code, 0, output)
        self.before = monitor_processes()
        # No options are passed, so the monitor may open a browser: it can outlive the kill, harmless on a runner.
        ps_run("Start-Process -FilePath $env:LRM_LNK", {"LRM_LNK": str(lnk)})
        answered = False
        deadline = time.monotonic() + 60
        while not answered and time.monotonic() < deadline:
            self.record()
            answered = answers_200()
            if not answered:
                time.sleep(1)
        self.stop_started()
        self.assertTrue(answered, f"no 200 from {URL} within 60 s")
        self.assertTrue(wait_until(lambda: not port_open(), 30), f"{URL} still accepts connections after the stop")

    def test_e4_drive_root_working_folder(self):
        letter = free_drive_letter()
        if letter is None:
            self.fail("no drive letter is free for subst: the drive-root test needs one on the runner")
        drive = f"{letter}:"
        project = self.temp_folder() / "project"
        project.mkdir()
        shutil.copyfile(INSTALLER, project / "install.cmd")
        (project / "monitor.cmd").write_bytes(b"@echo STUB-MONITOR-STARTED\r\n@exit /b 1\r\n")
        subprocess.run([SUBST, drive, str(project)], check=True, capture_output=True)
        self.addCleanup(subprocess.run, [SUBST, drive, "/D"], capture_output=True)
        # The real shortcut paths must stay absent while the real file runs with /dir. Claimed, so one that
        # appears is removed at the end; claim fails if one exists before the test.
        self.claim(self.programs / NAME)
        self.claim(self.desktop / NAME)
        # /dir never changes the link type, so the real key must be absent before the run and after it. A key that is
        # there before the test is left alone and fails the test. A key that a run leaves behind is deleted by the
        # cleanup below (remove_link_key deletes only a key that exists), so it cannot make e5 fail.
        if local.key_exists(LINK_KEY):
            self.fail(f"HKCU\\{LINK_KEY} existed before the test; it was left alone")
        self.addCleanup(remove_link_key)
        folder = self.temp_folder()
        code, output = local.run_script(f"{drive}\\install.cmd", f'/dir "{folder}"', self.cwd, real_env())
        self.assertEqual(code, 0, output)
        self.assertFalse((self.programs / NAME).exists() or (self.desktop / NAME).exists(), output)
        self.assertNotIn("STUB-MONITOR-STARTED", output)
        self.assertIn(local.DIR_LINK_LINE, [line.strip() for line in output.splitlines()], output)
        self.assertFalse(local.key_exists(LINK_KEY), output)
        target, workdir = local.read_shortcut(folder / NAME)[:2]
        self.assertEqual(workdir, f"{drive}\\")
        self.assertEqual(target, f"{drive}\\monitor.cmd")

    def test_e5_the_start_link_starts_the_monitor(self):
        if port_open():
            self.fail(f"port {PORT} is busy before the test starts: on the runner nothing else may listen on it")
        lnk = self.claim(self.programs / NAME)
        # /remove also looks in the Desktop folder, so a Desktop shortcut that was already there would be removed.
        self.claim(self.desktop / NAME)
        self.claim_link()
        # Registered before anything starts, so it runs even when the start or the wait fails.
        self.addCleanup(self.stop_started)
        code, output = self.run_real("")
        self.assertEqual(code, 0, output)
        default, protocol, kind, command = local.read_link(LINK_KEY)
        self.assertEqual(default, "URL:Live Resource Monitor")
        self.assertEqual((protocol, kind), ("", winreg.REG_SZ))
        self.assertTrue(command.endswith('monitor.cmd" --no-browser"'), command)
        self.assertNotIn("%1", command)
        self.assertIn(" /d /v:off /c ", command)
        self.assertIn(os.path.normcase(MONITOR_CMD), os.path.normcase(command), command)
        # Started the way a browser hands the link to Windows. The link itself passes --no-browser.
        self.before = monitor_processes()
        ps_run("Start-Process 'live-resource-monitor:start'", {})

        def answered_now():
            self.record()
            return answers_200()

        answered = wait_until(answered_now, 60)
        self.record()
        self.assertTrue(answered, f"no 200 from {URL} within 60 s")
        self.assertTrue(self.started, "the start link started no monitor process")
        status, answer = post_stop()
        self.assertEqual((status, answer), (202, b'{"ok":true}'))
        self.assertTrue(wait_until(lambda: not port_open(), 30), f"{URL} still accepts connections after the stop")
        self.assertTrue(wait_until(lambda: not alive(self.started), 30), "a started monitor process is still running")
        code, output = self.run_real("/remove")
        self.assertEqual(code, 0, output)
        self.assertIn(local.LINK_REMOVED, [line.strip() for line in output.splitlines()])
        self.assertFalse(local.key_exists(LINK_KEY), output)
        self.assertFalse(lnk.exists(), output)
