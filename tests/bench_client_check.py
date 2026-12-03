"""Stage-side checks, run with CHEM_HW_BACKEND=robonix against the fake-device bench (bench_wire_fake.py).

Uses the chem demo's own entry points (LiveDriver, read_passive_robot_state, grab_realsense, LiveWristCamera,
Cameras top frame, run_handoff recording) exactly as the stages call them.
"""

import json
import socket
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path

import chem_demo  # noqa: F401 - installs the device guard
from chem_demo import robonix_hw
from chem_demo.bottle_observation import read_gripper_position, read_passive_robot_state
from chem_demo.cameras import grab_c920, grab_realsense, load_roles
from chem_demo.wrist_camera import LiveWristCamera
from task_skills.chemistry.driver import LiveDriver, linear_frame


def check(ok, what):
    if not ok:
        raise SystemExit(f"FAIL: {what}")
    print(f"ok  {what}")


profile = json.loads(robonix_hw.PROFILE.read_text(encoding="utf-8"))
roles = load_roles()

# device guard
try:
    import pyrealsense2  # noqa: F401
    check(False, "pyrealsense2 blocked")
except ImportError:
    check(True, "pyrealsense2 blocked in a robonix stage process")
try:
    socket.create_connection((profile["arms"]["left"]["ip"], 29999), timeout=0.5)
    check(False, "controller port blocked")
except PermissionError:
    check(True, "controller dashboard port refused in a robonix stage process")

# arm
driver = LiveDriver(profile, allow_live=True, confirmation=lambda: True)
check(type(driver).__name__ == "RobonixLiveDriver", "LiveDriver resolves to RobonixLiveDriver")
rig = driver._rig("right", profile)
state = driver._read_state(rig)
check(state["mode"] == 5 and len(state["joints"]) == 6, f"right arm state via right_arm: {state['source']}")
check(read_passive_robot_state(profile["arms"]["left"]["ip"])["source"] == "30004 feedback", "passive state via left_arm")
check(driver._inverse_solution(rig, [-300, -160, 500], [180, 0, 90], [0] * 6, profile) == [1, 2, 3, 4, 5, 6], "IK")
try:
    driver._inverse_solution(rig, [0, 0, 950], [180, 0, 90], [0] * 6, profile)
    check(False, "unreachable IK raises")
except RuntimeError as error:
    check("InverseSolution on right" in str(error), f"unreachable IK raises the controller text: {error}")
check(driver._forward_solution(rig, [0] * 6, profile)["xyz"] == [100, 200, 300], "FK")
frame = linear_frame([-300.123456, -160.5, 520.0], [180.0, 0.0, 90.0])
reply = driver._send_motion(rig, frame, "MovL")
check(reply["result"] == "acknowledged" and reply["command"] == frame, f"MovL acknowledged unchanged: {frame}")
check(robonix_hw.dashboard("right", "SpeedFactor", 10).startswith("0,"), "dashboard SpeedFactor")
driver._configure_speed(rig, 10, linear=True)
check(True, "LiveDriver._configure_speed through the dashboard contract")
try:
    rig.dashboard.sendRecvMsg("GetAngle()")
    check(False, "raw dashboard refused")
except RuntimeError:
    check(True, "raw dashboard strings refused")

# jaw
jaw = driver._gripper(rig, profile)
check(jaw.move(146, 10, 0) == (0, 0), "jaw move 146")
check(jaw.get_current_position() == 146, "jaw reads 146 back")
check(read_gripper_position(profile["arms"]["left"]["gripper_port"], 22, [2048, 3052])["position"] == 255,
      "passive jaw read via left_gripper")

# cameras
color, depth, scale = grab_realsense(roles["top"], width=848, height=480, depth=True)
check(color.shape == (480, 848, 3) and depth.dtype.name == "uint16" and scale == 1e-4, "top oneshot RGB-D")
check(grab_c920().shape == (1080, 1920, 3), "C920 frame via front_camera (6 MB message)")
cam = LiveWristCamera(roles["right_wrist"], fps=15, warmup=6)
check(type(cam).__name__ == "RobonixWristCamera" and cam.K[0, 0] == 435.0 and cam.fps == 15, "wrist camera K, fps")
grab = cam.grab(flush=2, require_fresh_pair=True)
check(grab["depth"].dtype.name == "float32" and grab["capture_metadata"]["sdk"]["color_frame_counter"] == 1,
      "wrist aligned RGB-D grab")
cam.pause(); cam.resume(); cam.close()
check(True, "wrist pause/resume/close")
from chem_demo.run_neck_pick import Cameras
with ExitStack() as stack:
    sight = Cameras(stack, Path(tempfile.mkdtemp()))
    check(sight.top_frame().shape == (720, 1280, 3), "Cameras top_reference frame")
    sight.pause_streams()
from chem_demo.run_handoff import _start_recording, _stop_recording
out = Path(tempfile.mkdtemp())
process, video, _ = _start_recording(out)
check(process.poll() is None and "frame=12" in (out / "c920.progress").read_text(), "C920 recording started")
_stop_recording(process)
check(process.poll() is not None, "C920 recording stopped")
print("CLIENT CHECKS PASSED")
