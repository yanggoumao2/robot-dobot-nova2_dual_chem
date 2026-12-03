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


# -- operator confirmation of live runs (Kunyu 12-04: every live run a model asks for is confirmed first) --

def test_live_run_waits_for_the_operator_then_runs(tmp_path):
    from chem_skill import confirm
    r = runner(tmp_path, "print('[t] moved')", allow_live=True, confirm_live=True, confirm_timeout_s=20)
    run = r.start("titrate", "titrate", live=True, label="③ 滴定（真机）")
    time.sleep(0.8)
    state, detail = r.status(run.run_id)
    assert state == "PENDING" and run.process is None and "chem_skill.confirm" in detail
    assert confirm.main([run.run_id, "--repo", str(tmp_path)]) == 0
    state, detail = wait(r, run.run_id)
    assert state == "SUCCEEDED" and "moved" in detail
    assert not r.pending_file.exists() and not r.confirm_file.exists()


def test_unconfirmed_live_run_times_out_and_never_starts(tmp_path):
    r = runner(tmp_path, "print('[t] moved')", allow_live=True, confirm_live=True, confirm_timeout_s=1.0)
    run = r.start("stir", "stir", live=True)
    state, detail = wait(r, run.run_id)
    assert state == "CANCELED" and "did not confirm" in detail and run.process is None


def test_cancel_while_pending_starts_nothing_and_writes_no_stop_file(tmp_path):
    r = runner(tmp_path, "print('[t] moved')", allow_live=True, confirm_live=True, confirm_timeout_s=20)
    run = r.start("bottle", "bottle", live=True)
    accepted, detail = r.cancel(run.run_id)
    assert accepted and "nothing moved" in detail
    state, _ = wait(r, run.run_id)
    assert state == "CANCELED" and run.process is None and not r.stop_file.exists()


def test_confirmation_of_another_run_id_is_refused(tmp_path):
    from chem_skill import confirm
    r = runner(tmp_path, "print('[t] moved')", allow_live=True, confirm_live=True, confirm_timeout_s=1.5)
    run = r.start("beaker", "beaker", live=True)
    assert confirm.main(["chem-not-this-one", "--repo", str(tmp_path)]) == 2
    state, _ = wait(r, run.run_id)
    assert state == "CANCELED" and run.process is None


def test_preflight_needs_no_confirmation(tmp_path):
    r = runner(tmp_path, "print('[t] planned')", allow_live=True, confirm_live=True)
    run = r.start("titrate", "titrate", live=False)
    assert wait(r, run.run_id)[0] == "SUCCEEDED"


# -- one bench, several providers --

def test_bench_lock_is_shared_between_providers(tmp_path):
    a = runner(tmp_path, "import time; time.sleep(1.5); print('[t] a done')")
    b = runner(tmp_path, "print('[t] b done')")          # another provider over the same repo
    run = a.start("bottle", "bottle", live=False)
    with pytest.raises(RuntimeError, match="占用"):
        b.start("titrate", "titrate", live=False)
    assert wait(a, run.run_id)[0] == "SUCCEEDED"
    assert wait(b, b.start("titrate", "titrate", live=False).run_id)[0] == "SUCCEEDED"


def test_bench_state_reports_arms_stop_file_and_the_holder(tmp_path):
    from chem_skill.bench import bench_state
    r = runner(tmp_path, "import time; time.sleep(1.0)")
    idle = {"mode": 4, "enabled": False, "pose": [0, 0, 0, 0, 0, 0]}
    ready, text = bench_state(r, arm_state=lambda side: idle, near_photo=lambda side, pose: True)
    assert ready and "可以开始" in text
    run = r.start("stir", "stir", live=False, label="④ 玻璃棒搅拌（只规划预检）")
    ready, text = bench_state(r, arm_state=lambda side: idle, near_photo=lambda side, pose: True)
    assert not ready and "玻璃棒搅拌" in text
    wait(r, run.run_id)
    r.stop_file.parent.mkdir(parents=True, exist_ok=True)
    r.stop_file.write_text("x")
    ready, text = bench_state(r, arm_state=lambda side: {**idle, "mode": 5}, near_photo=lambda side, pose: False)
    assert not ready and "STOP" in text and "不在拍照位" in text
