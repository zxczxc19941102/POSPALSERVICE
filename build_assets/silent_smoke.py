"""Verify the packaged application on a verified noninteractive Windows station."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

import psutil


ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = ROOT / "tests"
for source_dir in (ROOT, TESTS_DIR):
    if str(source_dir) not in sys.path:
        sys.path.insert(0, str(source_dir))

from run_tests_silent import isolated_desktop, suppress_native_error_dialogs
from mobile_verification import _ProcessJob, worker_startupinfo


def run_silent(exe: str, timeout: float = 60) -> dict[str, Any]:
    """Run the offline EXE self-check in an OS-named, noninteractive station.

    The child must attach and validate the actual station before it creates Tk.
    Job Object containment ensures only this smoke process tree is terminated.
    """
    if os.name != "nt":
        raise RuntimeError("The packaged EXE smoke check requires Windows.")
    executable = Path(exe).resolve(strict=True)
    if not executable.is_file():
        raise ValueError("The packaged executable was not found.")

    suppress_native_error_dialogs()
    report: dict[str, Any] = {
        "RESULT": "FAIL",
        "mode": "offline-exe-on-noninteractive-station",
    }
    with tempfile.TemporaryDirectory(prefix="pospal_exe_smoke_") as folder:
        directory = Path(folder)
        target = directory / executable.name
        shutil.copy2(executable, target)
        result_file = directory / "compiled_self_test.json"
        env = {key: value for key, value in os.environ.items()
               if not key.upper().startswith("PYTHON")}
        env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        for key in ("TCL_LIBRARY", "TK_LIBRARY"):
            env.pop(key, None)
        for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
            profile = directory / key
            profile.mkdir()
            env[key] = str(profile)

        process: subprocess.Popen[bytes] | None = None
        job: _ProcessJob | None = None
        known: dict[int, psutil.Process] = {}
        started = time.monotonic()
        with isolated_desktop() as (station, desktop):
            env["POSPAL_TEST_STATION"] = station
            env["POSPAL_TEST_DESKTOP"] = desktop
            startup = worker_startupinfo()
            try:
                process = subprocess.Popen(
                    [str(target), "--silent-smoke", str(result_file)],
                    cwd=directory,
                    env=env,
                    startupinfo=startup,
                    creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                known[process.pid] = psutil.Process(process.pid)
                try:
                    job = _ProcessJob(process)
                except BaseException:
                    process.kill()
                    process.communicate(timeout=10)
                    raise

                deadline = started + timeout
                while process.poll() is None and time.monotonic() < deadline:
                    try:
                        for child in psutil.Process(process.pid).children(recursive=True):
                            known[child.pid] = child
                    except psutil.Error:
                        pass
                    time.sleep(0.04)

                if process.poll() is None:
                    raise TimeoutError("The isolated executable smoke check timed out.")
                stdout, stderr = process.communicate(timeout=5)
                if not result_file.is_file():
                    details = (stderr or stdout or b"").decode("utf-8", "replace")[-1200:]
                    raise RuntimeError("The isolated executable did not produce a self-check report. " + details)

                report = json.loads(result_file.read_text(encoding="utf-8"))
                report["elapsed_ms"] = round((time.monotonic() - started) * 1000)
                report["exit_code"] = process.returncode
                report["PASS_exit_zero"] = process.returncode == 0
                report["PASS_noninteractive_station"] = bool(report.get("PASS_noninteractive_station"))
                gone, alive = psutil.wait_procs(list(known.values()), timeout=2)
                report["PASS_no_residual_process"] = not alive
                report["failed_checks"] = [name for name, value in report.items()
                                           if name.startswith("PASS_") and not value]
                report["RESULT"] = "PASS" if not report["failed_checks"] else "FAIL"
                return report
            finally:
                if job is not None:
                    job.close()
                if process is not None and process.poll() is None:
                    process.kill()
                    process.communicate(timeout=5)
                for child in reversed(list(known.values())):
                    try:
                        if child.is_running():
                            child.kill()
                            child.wait(timeout=5)
                    except (psutil.Error, OSError):
                        pass
