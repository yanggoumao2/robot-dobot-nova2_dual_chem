"""Robonix entry of the chem_demo skill: the whole flow (run / run/status / run/cancel) and the
read-only bench state (bench) over MCP. Each stage alone is its own provider (chem_skill.stage_main).

The skill never touches a device. Its runs start chem_demo.run_full_flow with CHEM_HW_BACKEND=robonix,
so each stage reaches the arms, jaws and cameras through the primitives registered in Atlas.
"""

from __future__ import annotations

import os

from robonix_api import Err, Ok, Skill
from nova2_mcp import (
    ChemBench_Request,
    ChemBench_Response,
    ChemRun_Request,
    ChemRun_Response,
    ChemRunCancel_Request,
    ChemRunCancel_Response,
    ChemRunStatus_Request,
    ChemRunStatus_Response,
)

from chem_skill.common import activate_runner, config_error
from chem_skill.runner import FlowRunner

skill = Skill(id=os.environ.get("RBNX_INSTANCE_NAME", "chem_demo"), namespace="robonix/skill/chem_demo")
runner: FlowRunner | None = None
settings: dict = {}


@skill.on_init
def init(cfg: dict):
    error = config_error(cfg)
    if error:
        return Err(error)
    settings.clear()
    settings.update(cfg)
    return Ok()


@skill.on_activate
def activate():
    """Bind to the bench primitives; wait (Deferred) until all eight are registered."""
    global runner
    runner, result = activate_runner(runner, settings)
    return result


@skill.on_deactivate
def deactivate():
    if runner is not None:
        runner.cancel_all()
    return Ok()


@skill.on_shutdown
def shutdown():
    return deactivate()


def _runner() -> FlowRunner:
    if runner is None:
        raise RuntimeError("chem_demo skill is not active")
    return runner


@skill.mcp("robonix/skill/chem_demo/run",
           description="Run the Nova2 dual-arm chemistry demo: bottle handoff pour, beaker pour, titration, "
                       "stirring. from_stage/to_stage pick a part (empty = all). live=false only plans with the "
                       "real controllers and cameras and does not move; live=true moves both arms.")
def run(req: ChemRun_Request) -> ChemRun_Response:
    started = _runner().start(req.from_stage.strip(), req.to_stage.strip(), bool(req.live))
    return ChemRun_Response(run_id=started.run_id, detail=started.detail)


@skill.mcp("robonix/skill/chem_demo/run/status", description="Read the state of a chemistry demo run.")
def run_status(req: ChemRunStatus_Request) -> ChemRunStatus_Response:
    state, detail = _runner().status(req.run_id)
    return ChemRunStatus_Response(state=state, detail=detail)


@skill.mcp("robonix/skill/chem_demo/run/cancel",
           description="Cancel a chemistry demo run: the stage stops itself, then both arms get StopScript.")
def run_cancel(req: ChemRunCancel_Request) -> ChemRunCancel_Response:
    accepted, detail = _runner().cancel(req.run_id)
    return ChemRunCancel_Response(accepted=accepted, detail=detail)


@skill.mcp("robonix/skill/chem_demo/bench",
           description="查看化学台状态（只读）：两臂是否在拍照位、是否使能，有没有 STOP 文件，当前或上一次运行。")
def bench(req: ChemBench_Request) -> ChemBench_Response:
    from chem_skill.bench import bench_state
    ready, summary = bench_state(_runner(), verbose=bool(req.verbose))
    return ChemBench_Response(ready=ready, summary=summary)


if __name__ == "__main__":
    skill.run()
