"""Robonix entry of the chem_demo skill: run / run/status / run/cancel over MCP.

The skill never touches a device. Its runs start chem_demo.run_full_flow with CHEM_HW_BACKEND=robonix,
so each stage reaches the arms, jaws and cameras through the primitives registered in Atlas.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from robonix_api import ATLAS, Deferred, Err, Ok, Skill
from nova2_mcp import (
    ChemRun_Request,
    ChemRun_Response,
    ChemRunCancel_Request,
    ChemRunCancel_Response,
    ChemRunStatus_Request,
    ChemRunStatus_Response,
)

from chem_skill.runner import FlowRunner

REPO_ROOT = Path(__file__).resolve().parents[5]
REQUIRED = {
    "robonix/primitive/arm/nova2/move": ("left_arm", "right_arm"),
    "robonix/primitive/gripper/nova2/servo": ("left_gripper", "right_gripper"),
    "robonix/primitive/camera/nova2/frame": ("top_camera", "left_wrist_camera", "right_wrist_camera", "front_camera"),
}

skill = Skill(id=os.environ.get("RBNX_INSTANCE_NAME", "chem_demo"), namespace="robonix/skill/chem_demo")
runner: FlowRunner | None = None
settings: dict = {}


def _stop_arms():
    from chem_demo.robonix_hw import stop_arms
    return stop_arms()


def _release_devices():
    from chem_demo.robonix_hw import RPC, close_cameras, provider
    close_cameras()
    try:
        RPC(provider("camera", "front"), "robonix/primitive/camera/nova2/record", action="stop")
    except Exception:  # noqa: BLE001 - no recording running
        pass


@skill.on_init
def init(cfg: dict):
    unknown = set(cfg) - {"allow_live", "python", "record", "cancel_grace_s"}
    if unknown:
        return Err(f"unsupported config key(s): {', '.join(sorted(unknown))}")
    if not isinstance(cfg.get("allow_live", False), bool):
        return Err("config.allow_live must be true or false")
    settings.clear()
    settings.update(cfg)
    return Ok()


@skill.on_activate
def activate():
    """Bind to the bench primitives; wait (Deferred) until all eight are registered."""
    global runner
    missing = []
    for contract, providers in REQUIRED.items():
        found = {c.provider_id for c in ATLAS.find_capability(contract_id=contract, transport="grpc")}
        missing += [p for p in providers if p not in found]
    if missing:
        return Deferred(f"bench primitives not ready: {', '.join(missing)}")
    if runner is None:
        runner = FlowRunner(REPO_ROOT, settings.get("python") or sys.executable,
                            allow_live=bool(settings.get("allow_live", False)),
                            record=bool(settings.get("record", True)),
                            cancel_grace_s=float(settings.get("cancel_grace_s", 60)),
                            stop_arms=_stop_arms, release_devices=_release_devices)
    return Ok()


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


if __name__ == "__main__":
    skill.run()
