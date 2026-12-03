"""Robonix entry of ONE chem_demo stage as its own skill (Kunyu 12-04: split the flow so a planner can
pick and order the parts). CHEM_STAGE selects bottle | beaker | titrate | stir; the provider serves
robonix/skill/chem_demo/<stage> with its /status and /cancel companions over MCP.

A stage run starts with both arms at the photo pose and ends there, disabled
(chem_demo.run_full_flow --from <stage> --to <stage>), so the stages can be called in any order.
"""

from __future__ import annotations

import os

from robonix_api import Err, Ok, Skill
from nova2_mcp import (
    ChemRunCancel_Request,
    ChemRunCancel_Response,
    ChemRunStatus_Request,
    ChemRunStatus_Response,
    ChemStage_Request,
    ChemStage_Response,
)

from chem_skill.common import activate_runner, config_error
from chem_skill.runner import STAGES, FlowRunner

STAGE = os.environ.get("CHEM_STAGE", "")
if STAGE not in STAGES:
    raise SystemExit(f"CHEM_STAGE must be one of {STAGES}, got {STAGE!r}")
LABELS = {"bottle": "① 瓶子交接倒液", "beaker": "② 烧杯倒液", "titrate": "③ 滴定", "stir": "④ 玻璃棒搅拌"}
LABEL = LABELS[STAGE]
BASE = f"robonix/skill/chem_demo/{STAGE}"

skill = Skill(id=os.environ.get("RBNX_INSTANCE_NAME", f"chem_{STAGE}"), namespace="robonix/skill/chem_demo")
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
        raise RuntimeError(f"chem_{STAGE} skill is not active")
    return runner


@skill.mcp(BASE, description=f"{LABEL}：两臂从拍照位出发，做完回拍照位并下使能。live=false 只用真实控制器和相机做规划预检、"
                             f"不运动；live=true 先等待操作员在工作站确认，确认后机械臂才运动。")
def start(req: ChemStage_Request) -> ChemStage_Response:
    live = bool(req.live)
    run = _runner().start(STAGE, STAGE, live, label=f"{LABEL}（{'真机' if live else '只规划预检'}）")
    return ChemStage_Response(run_id=run.run_id, detail=run.detail)


@skill.mcp(BASE + "/status", description=f"查询 {LABEL} 的运行状态。")
def status(req: ChemRunStatus_Request) -> ChemRunStatus_Response:
    state, detail = _runner().status(req.run_id)
    return ChemRunStatus_Response(state=state, detail=detail)


@skill.mcp(BASE + "/cancel", description=f"取消 {LABEL}：先让当前段自己停下，超时再对两臂发 StopScript。")
def cancel(req: ChemRunCancel_Request) -> ChemRunCancel_Response:
    accepted, detail = _runner().cancel(req.run_id)
    return ChemRunCancel_Response(accepted=accepted, detail=detail)


if __name__ == "__main__":
    skill.run()
