"""Tests for monitor.cmd, the launcher in the project root. Run from the project root:

    python -m pytest tests/test_launcher.py -v

Each test runs the launcher through cmd.exe, from the project folder or from a temporary folder, and
compares it with `python -m live_resource_monitor`. Most tests use only --help and an unknown option, so
they open no port. The one end-to-end test, test_demo_server_starts_and_answers, starts the demo server
on a free loopback port (--port 0, never 8765), reads its address, asks for the page and stops it again.
"""

import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import warnings
from pathlib import Path

if sys.platform != "win32":
    raise unittest.SkipTest("needs Windows: monitor.cmd is a Windows command file")

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = ROOT / "monitor.cmd"
SYSTEM32 = os.path.join(os.environ["SystemRoot"], "System32")
CMD = os.path.join(SYSTEM32, "cmd.exe")
TASKKILL = os.path.join(SYSTEM32, "taskkill.exe")
DROPPED = {"PYTHONPATH", "NODEFAULTCURRENTDIRECTORYINEXEPATH"}


def clean_env(path=None):
    """The environment of a user's shell, without PYTHONPATH, the cmd flag, any LRM_ variable (such as
    LRM_PATH or LRM_PY, which a caller's window may already hold) and .pyc files. Otherwise a caller's
    own LRM_ variable would be seen as a leak from the launcher."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in DROPPED and not key.upper().startswith("LRM_")
    }
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if path is not None:
        env["PATH"] = path
    return env


def run(script, args, cwd, env, delayed=False):
    """Run `script args` through cmd.exe, as a typed command does. With delayed, cmd.exe runs with delayed expansion
    on (/v:on), as a user's own setting would. Returns (return code, output)."""
    switches = "/d /v:on" if delayed else "/d"
    return run_command(f'"{CMD}" {switches} /s /c ""{script}" {args}"', cwd, env)


def run_command(command, cwd, env):
    """Run one whole cmd.exe command line, so that its later commands run in the same window.
    Returns (return code, output)."""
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
        out, err = proc.communicate(timeout=60)
    except subprocess.TimeoutExpired as exc:
        subprocess.run([TASKKILL, "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        proc.communicate()
        raise AssertionError(f"timed out after 60 s: {command}") from exc
    return proc.returncode, out + err


def read_lines(stream, lines, closed):
    """Pass each line of a process's output to the queue, then None when the output closes, and set `closed`.
    Runs in a thread, and keeps reading to the end so that the server never blocks on a full pipe."""
    for line in iter(stream.readline, ""):
        lines.put(line.rstrip("\r\n"))
    lines.put(None)
    closed.set()


def stop_tree(proc):
    """Kill the cmd process and everything it started, then wait until cmd has exited. Safe to call more than once.
    A monitor that detached from cmd (for example with start /b) is not in this tree."""
    if proc.poll() is None:
        subprocess.run([TASKKILL, "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    proc.wait(timeout=30)


def processes_with(marker):
    """The ids of the processes whose command line contains `marker`, in any letter case. Asks PowerShell, because
    wmic is not installed by default. The marker reaches PowerShell through the environment, not its command line,
    so the query does not match itself."""
    script = (
        "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf("
        "$env:LRM_TEST_MARKER, [StringComparison]::OrdinalIgnoreCase) -ge 0 } | ForEach-Object { $_.ProcessId }"
    )
    result = subprocess.run(
        [os.path.join(SYSTEM32, "WindowsPowerShell", "v1.0", "powershell.exe"),
         "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        env=dict(os.environ, LRM_TEST_MARKER=marker),
        timeout=60,
    )
    if result.returncode != 0:
        raise AssertionError(f"the process query exited {result.returncode}; stderr: {result.stderr}")
    return [int(text) for text in result.stdout.split() if text.isdigit()]


def stop_monitor(proc, closed, marker):
    """Cleanup: stop cmd's tree, then every process whose command line holds `marker` (the unique temp config path).
    That reaches a monitor that detached from cmd. Then wait until the output closes, so that the folder is free."""
    stop_tree(proc)
    for pid in processes_with(marker):
        subprocess.run([TASKKILL, "/T", "/F", "/PID", str(pid)], capture_output=True)
    closed.wait(timeout=30)


def port_accepts(port):
    """True when something accepts a connection on 127.0.0.1 at this port."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            return True
    except OSError:
        return False


def options(text):
    """The option names (for example --demo) that appear in a text."""
    return set(re.findall(r"--[a-z][a-z-]*", text))


def python_reference(args):
    """The Python command that the launcher stands in for, run from the project folder."""
    proc = subprocess.run(
        [sys.executable, "-m", "live_resource_monitor", *args],
        cwd=ROOT,
        env=clean_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    return proc.returncode, proc.stdout + proc.stderr


def copy_project(dest, line_ending=None):
    """Copy the package and monitor.cmd into `dest`. Returns the copied monitor.cmd.

    With line_ending "\\n" or "\\r\\n", every line ending of the copied launcher is that one.
    """
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        ROOT / "live_resource_monitor",
        dest / "live_resource_monitor",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    data = LAUNCHER.read_bytes()
    if line_ending is not None:
        data = data.replace(b"\r\n", b"\n").replace(b"\n", line_ending.encode("ascii"))
    launcher = dest / "monitor.cmd"
    launcher.write_bytes(data)
    return launcher


def good_py_stub(folder):
    """Write folder\\py.cmd. It records its arguments in folder\\args.txt and runs this test's Python
    without its first argument, so `py -3 -P -m ...` runs the real module."""
    stub = Path(folder) / "py.cmd"
    stub.write_text(
        "@echo off\n"
        'echo %*> "%~dp0args.txt"\n'
        f'"{sys.executable}" %2 %3 %4 %5 %6 %7 %8 %9\n'
        "exit /b %errorlevel%\n",
        encoding="utf-8",
    )


def pythonpath_stub(folder):
    """Write folder\\py.cmd. It records PYTHONPATH in folder\\pythonpath.txt as [value] and exits 0."""
    Path(folder, "py.cmd").write_text(
        "@echo off\n"
        '>"%~dp0pythonpath.txt" echo [%PYTHONPATH%]\n'
        "exit /b 0\n",
        encoding="utf-8",
    )


def recording_py_stub(folder):
    """Write folder\\py.cmd. It records PYTHONPATH in folder\\pythonpath.txt as [value], then runs this test's Python
    without its first argument, so `py -3 -P -m ...` runs the real module."""
    Path(folder, "py.cmd").write_text(
        "@echo off\n"
        '>"%~dp0pythonpath.txt" echo [%PYTHONPATH%]\n'
        f'"{sys.executable}" %2 %3 %4 %5 %6 %7 %8 %9\n'
        "exit /b %errorlevel%\n",
        encoding="utf-8",
    )


class LauncherTest(unittest.TestCase):
    def test_help_lists_the_python_options_from_any_folder(self):
        _, reference = python_reference(["--help"])
        with tempfile.TemporaryDirectory() as elsewhere:
            for cwd in (str(ROOT), elsewhere):
                with self.subTest(cwd=cwd):
                    code, output = run(LAUNCHER, "--help", cwd, clean_env())
                    self.assertEqual(code, 0, output)
                    self.assertEqual(options(output), options(reference))
                    self.assertIn("--demo", options(output))

    def test_unknown_option_gives_the_python_exit_code(self):
        reference_code, reference = python_reference(["--no-such-option"])
        self.assertNotEqual(reference_code, 0, reference)
        with tempfile.TemporaryDirectory() as elsewhere:
            code, output = run(LAUNCHER, "--no-such-option", elsewhere, clean_env())
        self.assertEqual(code, reference_code, output)
        self.assertIn("unrecognized arguments: --no-such-option", reference)
        self.assertIn("unrecognized arguments: --no-such-option", output)

    def test_same_named_package_in_the_current_folder_is_not_run(self):
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder) / "live_resource_monitor"
            package.mkdir()
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "__main__.py").write_text(
                'import sys\nprint("PLANTED-PACKAGE")\nsys.exit(7)\n', encoding="utf-8"
            )
            code, output = run(LAUNCHER, "--help", folder, clean_env())
        self.assertEqual(code, 0, output)
        self.assertNotIn("PLANTED-PACKAGE", output)
        self.assertIn("--demo", options(output))

    def test_quoted_value_with_a_space_is_one_argument(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            code, output = run(LAUNCHER, '--config "a b.json" --no-such-option', elsewhere, clean_env())
        self.assertEqual(code, 2, output)
        lines = [line for line in output.splitlines() if "unrecognized arguments:" in line]
        self.assertTrue(lines, output)
        self.assertTrue(
            lines[-1].strip().endswith("unrecognized arguments: --no-such-option"), output
        )
        self.assertNotIn("b.json", lines[-1])

    def test_lf_and_crlf_copies_work(self):
        _, reference = python_reference(["--help"])
        bad_code, _ = python_reference(["--no-such-option"])
        for ending in ("\n", "\r\n"):
            with self.subTest(line_ending=repr(ending)):
                with tempfile.TemporaryDirectory() as project, tempfile.TemporaryDirectory() as elsewhere:
                    launcher = copy_project(project, ending)
                    self.assertEqual(b"\r\n" in launcher.read_bytes(), ending == "\r\n")
                    code, output = run(launcher, "--help", elsewhere, clean_env())
                    self.assertEqual(code, 0, output)
                    self.assertEqual(options(output), options(reference))
                    code, output = run(launcher, "--no-such-option", elsewhere, clean_env())
                    self.assertEqual(code, bad_code, output)

    def test_project_folder_with_spaces_and_symbols(self):
        _, reference = python_reference(["--help"])
        with tempfile.TemporaryDirectory() as parent, tempfile.TemporaryDirectory() as elsewhere:
            launcher = copy_project(Path(parent) / "a b & (c)")
            code, output = run(launcher, "--help", elsewhere, clean_env())
        self.assertEqual(code, 0, output)
        self.assertEqual(options(output), options(reference))

    def test_standard_library_name_in_the_current_folder_is_not_run(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "json.py").write_text(
                'import sys\nprint("PLANTED-JSON")\nsys.exit(99)\n', encoding="utf-8"
            )
            code, output = run(LAUNCHER, "--help", folder, clean_env())
        self.assertEqual(code, 0, output)
        self.assertNotIn("PLANTED-JSON", output)
        self.assertIn("--demo", options(output))

    def test_pythonpath_is_the_project_folder_then_the_callers(self):
        with tempfile.TemporaryDirectory() as stub_folder, tempfile.TemporaryDirectory() as elsewhere:
            pythonpath_stub(stub_folder)
            path = stub_folder + ";" + SYSTEM32
            code, output = run(LAUNCHER, "--help", elsewhere, clean_env(path))
            self.assertEqual(code, 0, output)
            seen = (Path(stub_folder) / "pythonpath.txt").read_text(encoding="utf-8").strip()
            self.assertEqual(seen, "[" + str(ROOT) + "\\]")
            env = clean_env(path)
            env["PYTHONPATH"] = r"C:\lrm-caller-path"
            code, output = run(LAUNCHER, "--help", elsewhere, env)
            self.assertEqual(code, 0, output)
            seen = (Path(stub_folder) / "pythonpath.txt").read_text(encoding="utf-8").strip()
            self.assertEqual(seen, "[" + str(ROOT) + "\\;C:\\lrm-caller-path]")

    def test_py_command_in_the_current_folder_is_not_run(self):
        with tempfile.TemporaryDirectory() as stub_folder, tempfile.TemporaryDirectory() as folder:
            good_py_stub(stub_folder)
            Path(folder, "py.cmd").write_text("@echo PLANTED-PY\n@exit /b 98\n", encoding="utf-8")
            env = clean_env(stub_folder + ";" + SYSTEM32)
            code, output = run(LAUNCHER, "--help", folder, env)
            recorded = (Path(stub_folder) / "args.txt").exists()
        self.assertEqual(code, 0, output)
        self.assertNotIn("PLANTED-PY", output)
        self.assertIn("--demo", options(output))
        self.assertTrue(recorded, "the py.cmd on PATH was not called")

    def test_py_command_in_the_current_folder_without_py_on_path(self):
        with tempfile.TemporaryDirectory() as stub_folder, tempfile.TemporaryDirectory() as folder:
            Path(stub_folder, "python.cmd").write_text(
                "@echo off\n"
                'echo %*> "%~dp0args.txt"\n'
                f'"{sys.executable}" %*\n'
                "exit /b %errorlevel%\n",
                encoding="utf-8",
            )
            Path(folder, "py.cmd").write_text("@echo PLANTED-PY\n@exit /b 98\n", encoding="utf-8")
            code, output = run(LAUNCHER, "--help", folder, clean_env(stub_folder + ";" + SYSTEM32))
            self.assertEqual(code, 0, output)
            recorded = (Path(stub_folder) / "args.txt").read_text(encoding="utf-8").strip()
        self.assertNotIn("PLANTED-PY", output)
        self.assertIn("--demo", options(output))
        self.assertTrue(recorded.startswith("-P -m live_resource_monitor --help"), recorded)

    def test_py_is_used_when_on_path(self):
        with tempfile.TemporaryDirectory() as stub_folder, tempfile.TemporaryDirectory() as elsewhere:
            good_py_stub(stub_folder)
            env = clean_env(stub_folder + ";" + SYSTEM32)
            code, output = run(LAUNCHER, "--help", elsewhere, env)
            self.assertEqual(code, 0, output)
            recorded = (Path(stub_folder) / "args.txt").read_text(encoding="utf-8").strip()
            bad_code, bad_output = run(LAUNCHER, "--no-such-option", elsewhere, env)
        self.assertTrue(recorded.startswith("-3 -P -m live_resource_monitor --help"), recorded)
        self.assertEqual(bad_code, 2, bad_output)

    def test_python_is_used_without_py(self):
        _, reference = python_reference(["--help"])
        with tempfile.TemporaryDirectory() as stub_folder, tempfile.TemporaryDirectory() as elsewhere:
            Path(stub_folder, "python.cmd").write_text(
                "@echo off\n"
                'echo %*> "%~dp0args.txt"\n'
                f'"{sys.executable}" %*\n'
                "exit /b %errorlevel%\n",
                encoding="utf-8",
            )
            code, output = run(LAUNCHER, "--help", elsewhere, clean_env(stub_folder + ";" + SYSTEM32))
            self.assertEqual(code, 0, output)
            recorded = (Path(stub_folder) / "args.txt").read_text(encoding="utf-8").strip()
        self.assertEqual(options(output), options(reference))
        self.assertTrue(recorded.startswith("-P -m live_resource_monitor --help"), recorded)

    def test_py_version_is_reported(self):
        if shutil.which("py") is None:
            warnings.warn("py -3 not tried: no py launcher on PATH", UserWarning, stacklevel=1)
            return
        proc = subprocess.run(
            ["py", "-3", "-c", "import sys; print(sys.version.split()[0], sys.executable)"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            env=clean_env(),
        )
        version = proc.stdout.strip()
        warnings.warn(f"py -3 runs Python {version}", UserWarning, stacklevel=1)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_no_variables_leak_into_the_callers_window(self):
        # call returns control to the rest of the line. setlocal keeps the launcher's variables local.
        # Each `if defined` echoes LEAKED-<name> only when the caller's window has that variable. The
        # echo text does not depend on the display language, unlike the "not defined" message of set.
        # The & operators have no space before them, so no trailing space ends up in a name or echo.
        command = (
            f'"{CMD}" /d /s /c "call "{LAUNCHER}" --help >nul && echo LAUNCHER-OK'
            "&if defined LRM_PATH echo LEAKED-LRM_PATH"
            "&if defined LRM_PY echo LEAKED-LRM_PY"
            "&if defined NoDefaultCurrentDirectoryInExePath echo LEAKED-NoDefaultCurrentDirectoryInExePath"
            "&if defined PYTHONPATH echo LEAKED-PYTHONPATH"
            '&set LRM_"'
        )
        with tempfile.TemporaryDirectory() as elsewhere:
            _, output = run_command(command, elsewhere, clean_env())
        self.assertIn("LAUNCHER-OK", output, output)
        self.assertNotIn("LEAKED", output, output)
        self.assertNotRegex(output, r"(?m)^LRM_\w*=", output)

    def test_bang_in_the_folder_survives_delayed_expansion(self):
        # cmd.exe runs with delayed expansion on, as /v:on or a user's setting would. monitor.cmd must turn it off
        # (setlocal DisableDelayedExpansion), or the "!" is lost from the project folder it puts in PYTHONPATH.
        # --help only: no server starts.
        _, reference = python_reference(["--help"])
        with tempfile.TemporaryDirectory() as parent, tempfile.TemporaryDirectory() as stub_folder:
            with tempfile.TemporaryDirectory() as elsewhere:
                project = Path(parent, "a!b")
                launcher = copy_project(project)
                recording_py_stub(stub_folder)
                env = clean_env(stub_folder + ";" + SYSTEM32)
                code, output = run(launcher, "--help", elsewhere, env, delayed=True)
            seen = (Path(stub_folder) / "pythonpath.txt").read_text(encoding="utf-8").strip()
        self.assertEqual(code, 0, output)
        self.assertEqual(options(output), options(reference))
        self.assertEqual(seen, "[" + str(project) + "\\]")

    def test_demo_server_starts_and_answers(self):
        # The only test that starts the server. --port 0 lets Windows pick a free loopback port, so 8765 is
        # never used. The launcher is run as a typed command would run it, with stdout piped.
        folder = tempfile.TemporaryDirectory(prefix="lrm-e2e-")
        self.addCleanup(folder.cleanup)
        config = Path(folder.name, "thresholds.json")
        args = f'--demo --no-browser --port 0 --config "{config}"'
        command = f'"{CMD}" /d /s /c ""{LAUNCHER}" {args}"'
        closed = threading.Event()
        proc = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=folder.name,
            env=clean_env(),
        )
        # Cleanups run last in first-in last-out order: the monitor is stopped first, then the folder is removed.
        self.addCleanup(stop_monitor, proc, closed, str(config))
        lines = queue.Queue()
        threading.Thread(target=read_lines, args=(proc.stdout, lines, closed), daemon=True).start()
        seen = []
        address = None
        deadline = time.monotonic() + 60
        while address is None:
            try:
                line = lines.get(timeout=max(deadline - time.monotonic(), 0))
            except queue.Empty:
                self.fail(f"no address line within 60 s; output so far: {seen}")
            if line is None:
                self.fail(f"the monitor exited (code {proc.wait(timeout=30)}) before its address line; output: {seen}")
            seen.append(line)
            if "http://127.0.0.1:" in line:
                address = line
        self.assertIn("(DEMO DATA)", address, seen)
        port = int(re.search(r"http://127\.0\.0\.1:(\d+)", address).group(1))
        # No proxy: the request must reach this PC's own server, whatever the caller's proxy settings are.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/", timeout=10) as response:
            status = response.status
            body = response.read().decode("utf-8", errors="replace")
        self.assertEqual(status, 200)
        self.assertRegex(body, r"<title>\s*Live Resource Monitor\s*</title>")
        # Stop cmd's tree and nothing else. A monitor that detached from cmd keeps the port open, so this check
        # fails for it; the cleanup then stops it by its command line.
        stop_tree(proc)
        deadline = time.monotonic() + 5
        while port_accepts(port) and time.monotonic() < deadline:
            time.sleep(0.2)
        self.assertFalse(port_accepts(port), f"port {port} still accepts connections after cmd's tree stopped")
