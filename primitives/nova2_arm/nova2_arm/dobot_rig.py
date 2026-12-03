"""One real Nova2 controller behind the arm primitive.

The primitive is the only process that opens the controller's dashboard (29999), motion (30003)
and feedback (30004) sockets. Every call goes through the same LiveDriver code the chem demo ran
on the bench (retry rules, exact status-0 echo for motion, 30004 decoding), so moving the demo
behind Robonix does not change what reaches the controller.

Nothing is opened at import or lifecycle time: the first request connects.
"""

from __future__ import annotations

import json
import math
import threading
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[5]
DEFAULT_PROFILE = REPO_ROOT / "task_skills" / "chemistry" / "profile.json"

# Settings and session commands the chem demo sends. Motion and kinematics have their own contracts.
DASHBOARD_NAMES = {
    "EnableRobot": 0, "DisableRobot": 0, "ClearError": 0, "PowerOn": 0, "StopScript": 0,
    "SpeedFactor": 1, "SpeedJ": 1, "AccJ": 1, "SpeedL": 1, "AccL": 1, "CP": 1, "Tool": 1, "User": 1,
    "GetErrorID": 0,
}
MOVE_KINDS = ("MovL", "JointMovJ")


def _finite(values: Sequence[float], count: int, label: str) -> list[float]:
    values = [float(v) for v in values]
    if len(values) != count or not all(math.isfinite(v) for v in values):
        raise ValueError(f"{label} needs {count} finite numbers, got {values}")
    return values


class DobotArmRig:
    """Dashboard, motion and feedback of one arm, opened lazily and serialised by one lock."""

    def __init__(self, side: str, profile_path: str | None = None):
        from task_skills.chemistry.driver import LiveDriver

        self.side = side
        self.profile_path = Path(profile_path) if profile_path else DEFAULT_PROFILE
        self.profile = json.loads(self.profile_path.read_text(encoding="utf-8"))
        if side not in self.profile.get("arms", {}):
            raise ValueError(f"profile {self.profile_path} has no '{side}' arm")
        self.ip = self.profile["arms"][side]["ip"]
        # The device lease is a stage-process concept (one demo at a time); this process owns the
        # sockets for its arm only and never takes it.
        self.driver = LiveDriver(self.profile, allow_live=True, confirmation=lambda: True)
        self.rig = None
        self.lock = threading.RLock()

    def _connected(self, with_motion: bool = False):
        """Dashboard (+30004) for reads and IK; the motion port 30003 only once something must move."""
        if self.rig is None or (with_motion and self.rig.motion is None):
            self.rig = self.driver._rig(self.side, self.profile, with_motion=with_motion)
        return self.rig

    # -- contracts -----------------------------------------------------------------------------

    def state(self, passive: bool) -> dict[str, Any]:
        if passive:
            from chem_demo.bottle_observation import read_passive_robot_state
            return read_passive_robot_state(self.ip)
        with self.lock:
            return self.driver._read_state(self._connected())

    def dashboard(self, name: str, args: Sequence[int]) -> str:
        if name not in DASHBOARD_NAMES:
            raise ValueError(f"dashboard command {name!r} is not allowed through Robonix")
        if len(args) != DASHBOARD_NAMES[name]:
            raise ValueError(f"{name} takes {DASHBOARD_NAMES[name]} integer argument(s), got {list(args)}")
        with self.lock:
            rig = self._connected()
            return str(getattr(rig.dashboard, name)(*[int(a) for a in args]))

    def kinematics(self, op: str, values: Sequence[float], seed: Sequence[float]) -> list[float]:
        with self.lock:
            rig = self._connected()
            if op == "inverse":
                pose = _finite(values, 6, "inverse pose")
                return self.driver._inverse_solution(rig, pose[:3], pose[3:], _finite(seed, 6, "seed"), self.profile)
            if op == "forward":
                solved = self.driver._forward_solution(rig, _finite(values, 6, "joints"), self.profile)
                return list(solved["xyz"]) + list(solved["rpy"])
        raise ValueError(f"kinematics op must be 'inverse' or 'forward', got {op!r}")

    def move(self, kind: str, values: Sequence[float]) -> dict[str, Any]:
        from task_skills.chemistry.driver import joint_frame, linear_frame

        if kind not in MOVE_KINDS:
            raise ValueError(f"move kind must be one of {MOVE_KINDS}, got {kind!r}")
        values = _finite(values, 6, kind)
        command = linear_frame(values[:3], values[3:]) if kind == "MovL" else joint_frame(values)
        with self.lock:
            return self.driver._send_motion(self._connected(with_motion=True), command, kind)

    def joint_feedback(self) -> dict[str, Any]:
        """30004 packet for the standard joint_states stream (read-only, own socket)."""
        from task_skills.chemistry.driver import _Feedback

        feedback = getattr(self, "_feedback", None)
        if feedback is None:
            feedback = self._feedback = _Feedback(self.ip)
        return feedback.read()

    def close(self) -> None:
        with self.lock:
            feedback, self._feedback = getattr(self, "_feedback", None), None
            if feedback is not None:
                feedback.close()
            self.driver.close()
            self.rig = None
