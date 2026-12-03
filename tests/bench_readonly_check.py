"""Read-only check of the real bench through Robonix: nothing is enabled, moved or commanded.

Run with CHEM_HW_BACKEND=robonix against a booted robonix_manifest.workstation.check.yaml. Uses only:
  arm      nova2/state (passive 30004 and dashboard GetAngle/RobotMode/GetPose), nova2/kinematics (the
           controller computes IK/FK of the CURRENT pose; no motion)
  jaw      nova2/servo op=read_passive (ReadPos only; no torque-limit write)
  cameras  top one-shot RGB-D, top reference frame, each wrist aligned RGB-D grab, one C920 frame
Writes summary.json and the images into --out.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import cv2
import numpy as np

import chem_demo  # noqa: F401 - device guard: this process cannot reach the devices directly
from chem_demo import robonix_hw
from chem_demo.bottle_observation import read_gripper_position, read_passive_robot_state
from chem_demo.cameras import grab_c920, grab_realsense, load_roles
from chem_demo.wrist_camera import LiveWristCamera
from task_skills.chemistry.driver import LiveDriver, angle_delta


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    assert robonix_hw.enabled(), "run with CHEM_HW_BACKEND=robonix"
    profile = json.loads(robonix_hw.PROFILE.read_text(encoding="utf-8"))
    roles = load_roles()
    summary: dict = {"time": time.strftime("%F %T"), "arms": {}, "jaws": {}, "cameras": {}}
    failures = []

    def step(name, fn):
        t = time.perf_counter()
        try:
            value = fn()
            print(f"ok   {name} ({(time.perf_counter() - t) * 1000:.0f} ms)", flush=True)
            return value
        except Exception as error:  # noqa: BLE001 - report every check, then fail at the end
            failures.append(f"{name}: {type(error).__name__}: {error}")
            print(f"FAIL {name}: {type(error).__name__}: {error}", flush=True)
            return None

    # allow_live=False: any motion frame would be refused by LiveDriver._require_live before leaving.
    driver = LiveDriver(profile, allow_live=False)
    for side in ("left", "right"):
        arm = summary["arms"][side] = {}
        passive = step(f"{side} arm passive 30004 state", lambda: read_passive_robot_state(profile["arms"][side]["ip"]))
        rig = driver._rig(side, profile, with_motion=False)
        dash = step(f"{side} arm dashboard state", lambda: driver._read_state(rig))
        if passive:
            arm["passive"] = {k: passive[k] for k in ("mode", "enabled", "pose", "joints")}
        if dash:
            arm["dashboard"] = dash
            pose, joints = dash["pose"], dash["joints"]
            ik = step(f"{side} arm IK of current pose (seed = current joints)",
                      lambda: driver._inverse_solution(rig, pose[:3], pose[3:], joints, profile))
            fk = step(f"{side} arm FK of current joints", lambda: driver._forward_solution(rig, joints, profile))
            if ik:
                arm["ik_joint_error_deg"] = max(abs(angle_delta(a, b)) for a, b in zip(ik, joints))
            if fk:
                arm["fk_position_error_mm"] = math.dist(fk["xyz"], pose[:3])
            if passive:
                arm["passive_vs_dashboard_mm"] = math.dist(passive["pose"][:3], pose[:3])
        jaw = step(f"{side} jaw passive ReadPos",
                   lambda: read_gripper_position(profile["arms"][side]["gripper_port"],
                                                 profile["arms"][side]["gripper_id"], profile["arms"][side]["servo_pos"]))
        if jaw:
            summary["jaws"][side] = jaw

    def save(name, image):
        if image is not None:
            cv2.imwrite(str(out / name), image)

    top = step("top one-shot RGB-D 848x480", lambda: grab_realsense(roles["top"], width=848, height=480, depth=True))
    if top:
        color, depth, scale = top
        save("top.png", color)
        valid = depth[depth > 0]
        summary["cameras"]["top"] = {"shape": list(color.shape), "depth_scale": scale,
                                     "depth_valid_fraction": round(float(valid.size) / depth.size, 3),
                                     "depth_median_mm": float(np.median(valid)) if valid.size else None}
    reference = step("top reference frame (calibrated 1280x720 grid)", robonix_hw.top_reference_frame)
    save("top_reference.png", reference)
    robonix_hw.close_cameras(["top"])
    for role in ("left_wrist", "right_wrist"):
        def wrist(role=role):
            camera = LiveWristCamera(roles[role], fps=15, warmup=6)
            try:
                return camera.grab(flush=2, require_fresh_pair=True), camera.K.tolist()
            finally:
                camera.close()
        grabbed = step(f"{role} aligned RGB-D grab", wrist)
        if grabbed:
            frame, K = grabbed
            save(f"{role}.png", frame["color"])
            valid = frame["depth"][frame["depth"] > 0]
            summary["cameras"][role] = {"shape": list(frame["color"].shape), "fx": K[0][0],
                                        "depth_valid_fraction": round(float(valid.size) / frame["depth"].size, 3),
                                        "skew_ms": frame["capture_metadata"]["sdk"].get("color_depth_timestamp_delta_ms")}
    front = step("C920 frame", grab_c920)
    save("front.png", front)
    if front is not None:
        summary["cameras"]["front"] = {"shape": list(front.shape)}

    summary["failures"] = failures
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
