"""Device stand-ins for bench_wire_fake.py: the primitives' real code with only the device class swapped.

Each fake appends what reached the "device" to $NOVA2_FAKE_LOG (JSON lines) so the test can check that a
stage-side call arrived unchanged at the bottom of the primitive.
"""

from __future__ import annotations

import json
import os
import time

import numpy as np


def record(kind: str, **fields) -> None:
    path = os.environ.get("NOVA2_FAKE_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as out:
            out.write(json.dumps({"kind": kind, "provider": os.environ.get("RBNX_INSTANCE_NAME"), **fields}) + "\n")


class FakeArmRig:
    def __init__(self, side, profile_path=None):
        from nova2_arm.dobot_rig import DASHBOARD_NAMES
        self.names = DASHBOARD_NAMES
        self.side = side
        self.joints = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0]
        self.pose = [-300.0, -160.0, 535.0, 180.0, 0.0, 90.0]

    def state(self, passive):
        return {"source": "30004 feedback" if passive else "dashboard", "mode": 5, "joints": list(self.joints),
                "pose": list(self.pose), "enabled": 1}

    def dashboard(self, name, args):
        if name not in self.names:
            raise ValueError(f"dashboard command {name!r} is not allowed through Robonix")
        record("dashboard", name=name, args=list(args))
        return f"0,{{}},{name}({','.join(str(a) for a in args)});"

    def kinematics(self, op, values, seed):
        if op == "inverse":
            if values[2] > 900:
                raise RuntimeError(f"InverseSolution on {self.side}: status -1 (no solution)")
            return [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
        return [100.0, 200.0, 300.0, 180.0, 0.0, 90.0]

    def move(self, kind, values):
        from task_skills.chemistry.driver import joint_frame, linear_frame
        command = linear_frame(values[:3], values[3:]) if kind == "MovL" else joint_frame(values)
        record("move", command=command)
        if kind == "MovL":
            self.pose = list(values)
        else:
            self.joints = list(values)
        return {"command": command, "raw_reply": f"0,{{}},{command};", "result": "acknowledged"}

    def joint_feedback(self):
        return {"q_actual": list(self.joints), "qd_actual": [0.0] * 6}

    def close(self):
        pass


class _FakeServo:
    def __init__(self):
        self.position = 255

    def get_current_position(self):
        return self.position

    def move(self, position, speed, force):
        record("jaw", position=position, speed=speed)
        self.position = position
        return 0, 0

    def disconnect(self):
        pass


def fake_jaw_class():
    from nova2_gripper.feetech import FeetechJaw

    class FakeJaw(FeetechJaw):
        def _gripper(self):
            if self.device is None:
                self.device = _FakeServo()
            return self.device

        def read_passive(self):
            return {"position": self.read(), "raw_position": 3052}

    return FakeJaw


class FakeRealsense:
    def __init__(self, role):
        self.role, self.streaming = role, False

    def oneshot(self, width, height, warmup, fps, depth):
        record("oneshot", width=width, height=height, depth=depth)
        color = np.full((height, width, 3), 7, np.uint8)
        return color, (np.full((height, width), 500, np.uint16) if depth else None), {"depth_scale_m_per_raw_unit": 1e-4}

    def stream(self, width, height, fps, warmup, flush, fresh_pair):
        record("stream", width=width, height=height, fps=fps, flush=flush, fresh_pair=fresh_pair)
        self.streaming = True
        sdk = {"color_frame_counter": 1, "color_depth_timestamp_delta_ms": 0.0}
        return (np.full((height, width, 3), 9, np.uint8), np.full((height, width), 321.5, np.float32),
                {"t": time.time(), "capture_metadata": {"source": "realsense", "sdk": sdk}})

    def top_reference(self):
        record("top_reference")
        return np.zeros((720, 1280, 3), np.uint8), None, {}

    def control(self, action, mode, warmup):
        record("control", action=action, mode=mode)
        if action == "describe":
            return {"source": "realsense", "serial": self.role, "stream": {"width_px": 848, "height_px": 480, "fps": 15},
                    "intrinsics": {"matrix_px": [[435.0, 0, 424.0], [0, 435.0, 240.0], [0, 0, 1]],
                                   "distortion_coefficients": [0.0] * 5},
                    "depth_scale_m_per_raw_unit": 1e-4, "depth_scale_mm_per_raw_unit": 0.1, "streaming": self.streaming}
        self.streaming = action == "resume"
        return {"streaming": self.streaming}

    def close_all(self):
        self.streaming = False


class FakeFront:
    def __init__(self):
        self.running = False

    def frame(self, width, height, settle_s):
        record("c920", width=width, height=height)
        return np.full((height or 1080, width or 1920, 3), 3, np.uint8), None, {}

    def record(self, action, path, progress, width, height, fps):
        record("record", action=action, path=path)
        if action == "start":
            self.running = True
            with open(progress, "w", encoding="utf-8") as out:
                out.write("frame=12\n")
        elif action == "stop":
            self.running = False
        return {"running": self.running, "return_code": -1 if self.running else 0}

    def close_all(self):
        self.running = False


def patch(module: str) -> None:
    if module == "nova2_arm.driver":
        import nova2_arm.dobot_rig as rig
        rig.DobotArmRig = FakeArmRig
    elif module == "nova2_gripper.driver":
        import nova2_gripper.feetech as feetech
        feetech.FeetechJaw = fake_jaw_class()
    elif module == "nova2_camera.driver":
        import nova2_camera.rig as rig
        rig.RealsenseCamera, rig.FrontCamera = FakeRealsense, FakeFront
