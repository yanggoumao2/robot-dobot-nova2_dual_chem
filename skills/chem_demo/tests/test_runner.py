"""FlowRunner: the safety rules of the chem_demo skill, with real child processes but no robot."""

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from chem_skill.runner import FlowRunner  # noqa: E402


def runner(tmp_path, script="print('[t] done')", **kw):
    """A FlowRunner whose 'flow' is a tiny python program instead of chem_demo.run_full_flow."""
    fake = tmp_path / "chem_demo"
    fake.mkdir(exist_ok=True)
    (fake / "__init__.py").write_text("")
    (fake / "run_full_flow.py").write_text(script)
    return FlowRunner(tmp_path, sys.executable, **{"allow_live": False, **kw})


def wait(r, run_id, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state, detail = r.status(run_id)
        if state in ("SUCCEEDED", "FAILED", "CANCELED"):
            return state, detail
        time.sleep(0.1)
    raise AssertionError("run did not finish")


def test_live_refused_unless_allowed(tmp_path):
    with pytest.raises(RuntimeError, match="allow_live"):
        runner(tmp_path).start("", "", live=True)


def test_preflight_runs_with_robonix_backend_and_reports_last_line(tmp_path):
    r = runner(tmp_path, "import os, sys; print(os.environ['CHEM_HW_BACKEND'], sys.argv[1:])")
    run = r.start("beaker", "titrate", live=False)
    assert run.argv[-5:] == ["--preflight", "--from", "beaker", "--to", "titrate"]
    state, detail = wait(r, run.run_id)
    assert state == "SUCCEEDED" and "robonix" in detail and "--preflight" in detail


def test_stage_order_and_names(tmp_path):
    r = runner(tmp_path)
    with pytest.raises(RuntimeError, match="comes after"):
        r.start("stir", "bottle", live=False)
    with pytest.raises(RuntimeError, match="unknown stage"):
        r.start("mix", "", live=False)


def test_failure_and_one_run_at_a_time(tmp_path):
    r = runner(tmp_path, "import time, sys; time.sleep(1.5); print('[t] 第二段失败'); sys.exit(3)")
    run = r.start("", "", live=False)
    with pytest.raises(RuntimeError, match="still active"):
        r.start("", "", live=False)
    state, detail = wait(r, run.run_id)
    assert state == "FAILED" and "exit 3" in detail and "第二段失败" in detail


def test_cancel_writes_stop_file_then_terminates_and_blocks_restart(tmp_path):
    stopped = []
    r = runner(tmp_path, "import time; time.sleep(60)", allow_live=True, cancel_grace_s=0.5,
               stop_arms=lambda: stopped.append(True))
    run = r.start("", "", live=True)
    assert r.cancel(run.run_id)[0]
    assert r.stop_file.exists()
    state, _ = wait(r, run.run_id)
    assert state == "CANCELED" and stopped == [True]
    with pytest.raises(RuntimeError, match="STOP"):
        r.start("", "", live=True)
