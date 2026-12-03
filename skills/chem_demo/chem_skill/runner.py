"""Runs of chem_demo.run_full_flow for the skill: start, status, cancel. No Robonix imports here.

Each run is the bench-validated flow command in its own process group, with CHEM_HW_BACKEND=robonix
so every stage reaches the arms, jaws and cameras through the deployment's primitives.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

STAGES = ("bottle", "beaker", "titrate", "stir")
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELED", "TIMEOUT"}


@dataclass
class FlowRun:
    run_id: str
    argv: list[str]
    live: bool
    log_path: Path
    state: str = "PENDING"
    detail: str = "queued"
    cancel_requested: bool = False
    process: subprocess.Popen | None = None
    threads: list[threading.Thread] = field(default_factory=list)


class FlowRunner:
    def __init__(self, repo_root: Path, python: str, *, allow_live: bool, record: bool = True,
                 cancel_grace_s: float = 60.0, stop_arms: Callable[[], object] = lambda: None,
                 release_devices: Callable[[], object] = lambda: None, popen=subprocess.Popen,
                 extra_env: dict[str, str] | None = None):
        self.repo_root = Path(repo_root)
        self.python = python
        self.allow_live = allow_live
        self.record = record
        self.cancel_grace_s = float(cancel_grace_s)
        self.stop_arms = stop_arms
        self.release_devices = release_devices
        self.popen = popen
        self.extra_env = dict(extra_env or {})
        self.stop_file = self.repo_root / "calibration-data" / "chem-demo" / "STOP"
        self.log_dir = self.repo_root / "calibration-data" / "chem-demo" / "robonix-runs"
        self.lock = threading.Lock()
        self.runs: dict[str, FlowRun] = {}

    # -- start -----------------------------------------------------------------------------------

    def argv(self, from_stage: str, to_stage: str, live: bool) -> list[str]:
        start = from_stage or STAGES[0]
        end = to_stage or STAGES[-1]
        for name in (start, end):
            if name not in STAGES:
                raise RuntimeError(f"unknown stage {name!r}; stages are {', '.join(STAGES)}")
        if STAGES.index(start) > STAGES.index(end):
            raise RuntimeError(f"from_stage {start} comes after to_stage {end}")
        argv = [self.python, "-X", "utf8", "-u", "-m", "chem_demo.run_full_flow",
                "--live" if live else "--preflight", "--from", start, "--to", end]
        if live and not self.record:
            argv.append("--no-record")
        return argv

    def start(self, from_stage: str, to_stage: str, live: bool) -> FlowRun:
        if live and not self.allow_live:
            raise RuntimeError("live runs are disabled in this deployment (skill config allow_live: false); "
                               "run with live=false to plan only")
        if self.stop_file.exists():
            raise RuntimeError(f"{self.stop_file} exists: a run was stopped. Check the bench, delete the file, "
                               "then start again")
        argv = self.argv(from_stage, to_stage, live)
        with self.lock:
            busy = [r.run_id for r in self.runs.values() if r.state not in TERMINAL]
            if busy:
                raise RuntimeError(f"run {busy[0]} is still active; one flow at a time")
            run_id = f"chem-{time.strftime('%Y%m%d_%H%M%S')}-{uuid.uuid4().hex[:6]}"
            self.log_dir.mkdir(parents=True, exist_ok=True)
            run = FlowRun(run_id, argv, live, self.log_dir / f"{run_id}.log")
            self.runs[run_id] = run
        env = {**os.environ, **self.extra_env, "CHEM_HW_BACKEND": "robonix", "PYTHONPATH":
               os.pathsep.join(p for p in (str(self.repo_root), os.environ.get("PYTHONPATH", "")) if p)}
        log = open(run.log_path, "w", encoding="utf-8")
        try:
            run.process = self.popen(argv, cwd=str(self.repo_root), env=env, stdin=subprocess.DEVNULL,
                                     stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        except Exception as error:
            log.close()
            self._finish(run, "FAILED", f"could not start the flow: {error}")
            raise RuntimeError(f"could not start the flow: {error}") from error
        log.close()
        run.state, run.detail = "RUNNING", "run_full_flow " + " ".join(argv[6:])
        watcher = threading.Thread(target=self._watch, args=(run,), name=f"watch-{run_id}", daemon=True)
        run.threads.append(watcher)
        watcher.start()
        return run

    # -- progress --------------------------------------------------------------------------------

    def last_line(self, run: FlowRun) -> str:
        try:
            lines = [line.strip() for line in run.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                     if line.strip()]
        except OSError:
            return ""
        return lines[-1][-300:] if lines else ""

    def _watch(self, run: FlowRun) -> None:
        code = run.process.wait()
        if run.cancel_requested:
            self._finish(run, "CANCELED", f"canceled (exit {code}); {self.last_line(run)}")
        elif code == 0:
            self._finish(run, "SUCCEEDED", self.last_line(run) or "flow finished")
        else:
            self._finish(run, "FAILED", f"exit {code}: {self.last_line(run)}")

    def _finish(self, run: FlowRun, state: str, detail: str) -> None:
        try:
            self.release_devices()       # kept-open camera streams, a recording left running
        except Exception as error:  # noqa: BLE001 - the run's own outcome is what gets reported
            detail += f" (release: {error})"
        with self.lock:
            run.state, run.detail = state, f"{detail} [log {run.log_path}]"

    def status(self, run_id: str) -> tuple[str, str]:
        run = self._get(run_id)
        with self.lock:
            state, detail = run.state, run.detail
        if state == "RUNNING":
            detail = self.last_line(run) or detail
        return state, detail

    # -- cancel ----------------------------------------------------------------------------------

    def cancel(self, run_id: str) -> tuple[bool, str]:
        run = self._get(run_id)
        with self.lock:
            if run.state in TERMINAL:
                return True, f"already {run.state}"
            if run.cancel_requested:
                return True, "cancel already requested"
            run.cancel_requested = True
        # The stages' own stop path first: they poll this file, send StopScript and clean up.
        self.stop_file.parent.mkdir(parents=True, exist_ok=True)
        self.stop_file.write_text(f"canceled by Robonix skill run {run_id} at {time.strftime('%F %T')}\n",
                                  encoding="utf-8")
        enforcer = threading.Thread(target=self._enforce_cancel, args=(run,), daemon=True)
        run.threads.append(enforcer)
        enforcer.start()
        return True, f"STOP file written; StopScript and termination after {self.cancel_grace_s:.0f} s if still running"

    def _enforce_cancel(self, run: FlowRun) -> None:
        try:
            run.process.wait(timeout=self.cancel_grace_s)
            return
        except subprocess.TimeoutExpired:
            pass
        self.stop_arms()
        for sig, wait_s in ((signal.SIGTERM, 10.0), (signal.SIGKILL, 5.0)):
            try:
                os.killpg(run.process.pid, sig)
            except (ProcessLookupError, PermissionError):
                return
            try:
                run.process.wait(timeout=wait_s)
                return
            except subprocess.TimeoutExpired:
                continue

    def cancel_all(self) -> None:
        for run_id in [r.run_id for r in self.runs.values() if r.state not in TERMINAL]:
            self.cancel(run_id)

    def _get(self, run_id: str) -> FlowRun:
        with self.lock:
            if not run_id and self.runs:    # Executor compatibility: empty run_id = the latest run
                return list(self.runs.values())[-1]
            run = self.runs.get(run_id)
        if run is None:
            raise RuntimeError(f"unknown chem_demo run: {run_id!r}")
        return run
