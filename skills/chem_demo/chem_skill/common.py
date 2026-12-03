"""What every chem_demo skill provider shares: config checks, waiting for the bench primitives, the
runner, and the device helpers used on cancel. One async capability per provider (robonix_api names an
MCP tool after the last contract segment, and async companions must be <id>/status and <id>/cancel), so
the whole flow (chem_demo) and each stage (chem_bottle, ...) are separate providers over this code."""

from __future__ import annotations

import sys
from pathlib import Path

from robonix_api import ATLAS, Deferred, Ok

from chem_skill.runner import FlowRunner

REPO_ROOT = Path(__file__).resolve().parents[5]
REQUIRED = {
    "robonix/primitive/arm/nova2/move": ("left_arm", "right_arm"),
    "robonix/primitive/gripper/nova2/servo": ("left_gripper", "right_gripper"),
    "robonix/primitive/camera/nova2/frame": ("top_camera", "left_wrist_camera", "right_wrist_camera", "front_camera"),
}
CONFIG_KEYS = {"allow_live", "python", "record", "cancel_grace_s", "confirm_live", "confirm_timeout_s"}


def stop_arms():
    from chem_demo.robonix_hw import stop_arms as remote_stop
    return remote_stop()


def release_devices():
    from chem_demo.robonix_hw import RPC, close_cameras, provider
    close_cameras()
    try:
        RPC(provider("camera", "front"), "robonix/primitive/camera/nova2/record", action="stop")
    except Exception:  # noqa: BLE001 - no recording running
        pass


def config_error(cfg: dict) -> str | None:
    unknown = set(cfg) - CONFIG_KEYS
    if unknown:
        return f"unsupported config key(s): {', '.join(sorted(unknown))}"
    for key in ("allow_live", "confirm_live"):
        if not isinstance(cfg.get(key, False), bool):
            return f"config.{key} must be true or false"
    return None


def missing_primitives() -> list[str]:
    missing = []
    for contract, providers in REQUIRED.items():
        found = {c.provider_id for c in ATLAS.find_capability(contract_id=contract, transport="grpc")}
        missing += [p for p in providers if p not in found]
    return missing


def activate_runner(current: FlowRunner | None, settings: dict):
    """(runner, result) for on_activate: Deferred until all eight primitives are registered."""
    missing = missing_primitives()
    if missing:
        return current, Deferred(f"bench primitives not ready: {', '.join(missing)}")
    if current is None:
        current = FlowRunner(REPO_ROOT, settings.get("python") or sys.executable,
                             allow_live=bool(settings.get("allow_live", False)),
                             record=bool(settings.get("record", True)),
                             cancel_grace_s=float(settings.get("cancel_grace_s", 60)),
                             stop_arms=stop_arms, release_devices=release_devices,
                             confirm_live=bool(settings.get("confirm_live", False)),
                             confirm_timeout_s=float(settings.get("confirm_timeout_s", 600)))
    return current, Ok()
