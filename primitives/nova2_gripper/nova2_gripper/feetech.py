"""The real Feetech jaw of one Nova2 arm, behind the gripper primitive.

Only this process opens the jaw's serial port. Commands go through dobot_control's DobotGripper
(retries, latency timer, torque limit) exactly as the chem demo used it. The port is opened on the
first request, so booting Robonix sends nothing to the gripper.

Positions are the demo's 0..255 codes (255 = open). The standard width contracts convert with the
demo's linear estimate, 91.6 mm fully open (run_dropper.JAW_OPEN_MM: 180 codes held a 64 mm bottle).
"""

from __future__ import annotations

import json
import math
import threading
import time
from pathlib import Path
from typing import Any

from .model import GRASP_UNKNOWN, MOTION_MOVING, MOTION_STOPPED

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PROFILE = REPO_ROOT / "task_skills" / "chemistry" / "profile.json"
CODE_MAX = 255
DEFAULT_SPEED = 10          # percent, the demo's usual jaw speed
STILL_CODES = 1


class FeetechJaw:
    """MockGripper's interface on the physical jaw, plus code-level servo access."""

    def __init__(self, side: str, profile_path: str | None = None, jaw_open_mm: float = 91.6):
        self.side = side
        path = Path(profile_path) if profile_path else DEFAULT_PROFILE
        arms = json.loads(path.read_text(encoding="utf-8")).get("arms", {})
        if side not in arms:
            raise ValueError(f"profile {path} has no '{side}' arm")
        self.binding = arms[side]
        self.width_per_code_m = float(jaw_open_mm) / 1000.0 / CODE_MAX
        self.lock = threading.RLock()
        self.device = None
        self._active = False
        self._last = None

    # -- code level (robonix/primitive/gripper/nova2/servo) -------------------------------------

    def _gripper(self):
        if self.device is None:
            from dobot_control.gripper.dobot_gripper import DobotGripper
            self.device = DobotGripper(port=self.binding["gripper_port"], id_name=int(self.binding["gripper_id"]),
                                       servo_pos=list(self.binding["servo_pos"]))
        return self.device

    def read(self) -> int:
        with self.lock:
            return int(self._gripper().get_current_position())

    def read_passive(self) -> dict[str, Any]:
        """ReadPos without DobotGripper's torque-limit write, unless this process already holds the port."""
        with self.lock:
            if self.device is not None:
                return {"position": self.read(), "raw_position": -1, "source": "open DobotGripper"}
            from chem_demo.bottle_observation import read_gripper_position
            return read_gripper_position(self.binding["gripper_port"], int(self.binding["gripper_id"]),
                                         list(self.binding["servo_pos"]))

    def servo_move(self, position: int, speed: int, force: int) -> tuple[int, int]:
        with self.lock:
            result = self._gripper().move(int(position), int(speed), int(force))
        comm_result, servo_error = (list(result) + [None, None])[:2]
        return int(comm_result), int(servo_error)

    def close(self) -> None:
        with self.lock:
            device, self.device = self.device, None
        if device is not None:
            device.disconnect()

    # -- standard gripper contracts --------------------------------------------------------------

    @property
    def is_active(self) -> bool:
        return self._active

    def activate(self) -> None:
        self._active = True

    def deactivate(self) -> None:
        self._active = False
        self.close()

    def info(self) -> dict[str, Any]:
        return {
            "ok": True,
            "message": "Feetech jaw; width from the linear 91.6 mm-open estimate; no contact sensing",
            "grip_effort_configurable": False,
            "move_speed_configurable": True,
            "grip_speed_configurable": True,
            "open_speed_configurable": True,
            "opening_width_range_valid": True,
            "min_opening_width_m": 0.0,
            "max_opening_width_m": CODE_MAX * self.width_per_code_m,
            "gripping_force_range_valid": False,
            "min_gripping_force_n": 0.0,
            "max_gripping_force_n": 0.0,
            "grip_with_expected_object_width_supported": False,
            "grip_without_expected_object_width_supported": True,
        }

    def _speed(self, relative_speed: float) -> int | str:
        value = float(relative_speed)
        if not math.isfinite(value) or not 0.0 <= value <= 1.0:
            return "relative_speed must be a finite number in [0, 1]"
        return DEFAULT_SPEED if value == 0.0 else max(1, round(value * 100))

    def _go(self, code: int, relative_speed: float) -> dict[str, Any]:
        if not self._active:
            return {"ok": False, "message": "gripper is inactive"}
        speed = self._speed(relative_speed)
        if isinstance(speed, str):
            return {"ok": False, "message": speed}
        try:
            comm, error = self.servo_move(code, speed, 0)
        except Exception as exc:  # noqa: BLE001 - serial faults are reported, not raised
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}
        if comm != 0 or error != 0:
            return {"ok": False, "message": f"servo rejected the move (comm_result={comm}, servo_error={error})"}
        return {"ok": True, "message": f"jaw moving to code {code}"}

    def open(self, relative_speed: float = 0.0) -> dict[str, Any]:
        return self._go(CODE_MAX, relative_speed)

    def move(self, opening_width_m: float, relative_speed: float = 0.0) -> dict[str, Any]:
        width = float(opening_width_m)
        top = CODE_MAX * self.width_per_code_m
        if not math.isfinite(width) or not 0.0 <= width <= top:
            return {"ok": False, "message": f"opening_width_m must be between 0 and {top:.4f} m"}
        return self._go(round(width / self.width_per_code_m), relative_speed)

    def stop(self) -> dict[str, Any]:
        """Hold where the jaw is now (the servo has no separate halt)."""
        try:
            code = self.read()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"position unknown, cannot stop: {exc}"}
        return self._go(code, 0.0)

    def grip(self, relative_effort: float = 0.0, relative_speed: float = 0.0,
             expected_object_width_valid: bool = False, expected_object_width_m: float = 0.0) -> dict[str, Any]:
        if relative_effort != 0.0:
            return {"ok": False, "message": "relative_effort is not configurable on this jaw; use 0"}
        if expected_object_width_valid:
            return {"ok": False, "message": "expected object width is unsupported"}
        return self._go(0, relative_speed)   # the jaw stalls on the object

    def state(self) -> dict[str, Any]:
        now = time.time_ns()
        try:
            # Passive ReadPos while no command has opened the jaw: a state subscriber must not cause
            # DobotGripper's torque-limit write.
            code = int(self.read_passive()["position"])
        except Exception:  # noqa: BLE001 - one failed packet: report invalid width, keep streaming
            code = None
        moving = self._last is not None and code is not None and abs(code - self._last) > STILL_CODES
        self._last = code
        return {
            "opening_width_valid": code is not None,
            "opening_width_m": 0.0 if code is None else code * self.width_per_code_m,
            "grasp_state": GRASP_UNKNOWN,
            "stamp_sec": now // 1_000_000_000,
            "stamp_nanosec": now % 1_000_000_000,
            "motion_state": MOTION_MOVING if moving else MOTION_STOPPED,
        }
