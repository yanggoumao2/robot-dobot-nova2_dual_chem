"""The chem demo's hardware through Robonix: arms, jaws and cameras as Atlas capabilities.

With CHEM_HW_BACKEND=robonix (set by the chem_demo Robonix skill for its stage processes) the
stages keep every planning, vision and safety rule, but each hardware call becomes a gRPC call to
the deployment's primitives (primitives/ in this repository): nova2_arm (dobot backend), nova2_gripper (feetech)
and nova2_camera. The stage process itself is then barred from the devices: pyrealsense2 cannot be
imported, and controller ports and serial ports refuse to open (install_guard).

Seams, all switched on the same variable so the code paths stay identical otherwise:
  task_skills.chemistry.driver.LiveDriver -> RobonixLiveDriver (state, IK/FK, MovL/JointMovJ,
      dashboard settings, jaw servo)
  chem_demo.bottle_observation.read_passive_robot_state / read_gripper_position
  chem_demo.cameras.grab_realsense / grab_c920, chem_demo.wrist_camera.LiveWristCamera,
  chem_demo.run_neck_pick.Cameras top frame, chem_demo.run_handoff._start_recording
"""

from __future__ import annotations

import atexit
import json
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any, Sequence

import numpy as np

ENV = "CHEM_HW_BACKEND"
ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "task_skills" / "chemistry" / "profile.json"
CONTROLLER_PORTS = (29999, 30003, 30004)
MAX_MESSAGE = 64 * 1024 * 1024        # a 1080p C920 frame is ~6 MB; gRPC's default limit is 4 MB


def enabled() -> bool:
    return os.environ.get(ENV) == "robonix"


# -- device guard ----------------------------------------------------------------------------------

def install_guard() -> None:
    """Make direct device access fail loudly in a Robonix stage process."""
    import socket

    sys.modules["pyrealsense2"] = None   # import pyrealsense2 -> ImportError
    original = socket.socket.connect

    def connect(self, address):
        if isinstance(address, tuple) and len(address) >= 2 and address[1] in CONTROLLER_PORTS:
            raise PermissionError(f"{ENV}=robonix: the Nova2 controller {address} belongs to the arm primitive")
        return original(self, address)

    socket.socket.connect = connect
    try:
        import serial
    except ImportError:
        return

    def refuse(self, *args, **kwargs):
        raise PermissionError(f"{ENV}=robonix: serial ports belong to the gripper primitive")

    serial.Serial.open = refuse


# -- Atlas / gRPC ----------------------------------------------------------------------------------

def provider(kind: str, name: str) -> str:
    """Provider id for an arm/gripper side or a camera role; CHEM_ROBONIX_<KIND>_<NAME> overrides."""
    default = f"{name}_{kind}"
    return os.environ.get(f"CHEM_ROBONIX_{kind.upper()}_{name.upper()}", default)


class _Rpc:
    """One Atlas channel per (provider, contract), kept for the life of the process."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls: dict[tuple[str, str], Any] = {}
        self.channels: list[Any] = []
        self.consumer = f"chem_demo_stage_{os.getpid()}"
        atexit.register(self.close)

    def method(self, provider_id: str, contract: str):
        key = (provider_id, contract)
        with self.lock:
            call = self.calls.get(key)
            if call is None:
                import grpc
                from robonix_api import ATLAS
                from robonix_api.channel_grpc import binding

                channel = ATLAS.connect_capability(consumer_id=self.consumer, provider_id=provider_id,
                                                   contract_id=contract, transport="grpc")
                self.channels.append(channel)
                request_cls, response_cls, _, route = binding(channel.params, "rpc")
                wire = grpc.insecure_channel(channel.endpoint.removeprefix("http://"), options=[
                    ("grpc.enable_http_proxy", 0), ("grpc.max_receive_message_length", MAX_MESSAGE),
                    ("grpc.max_send_message_length", MAX_MESSAGE)])
                call = (wire.unary_unary(route, request_serializer=request_cls.SerializeToString,
                                         response_deserializer=response_cls.FromString), request_cls)
                self.calls[key] = call
        return call

    def __call__(self, provider_id: str, contract: str, timeout: float = 60.0, **fields):
        invoke, request_cls = self.method(provider_id, contract)
        return invoke(request_cls(**fields), timeout=timeout)

    def close(self) -> None:
        with self.lock:
            channels, self.channels, self.calls = self.channels, [], {}
        for channel in channels:
            try:
                channel.close()
            except Exception:  # noqa: BLE001 - process exit
                pass


RPC = _Rpc()
ARM = "robonix/primitive/arm/nova2/"
GRIPPER_SERVO = "robonix/primitive/gripper/nova2/servo"
CAMERA = "robonix/primitive/camera/nova2/"


def _profile() -> dict:
    return json.loads(PROFILE.read_text(encoding="utf-8"))


def arm_for_ip(ip: str) -> str:
    for side, binding in _profile()["arms"].items():
        if binding["ip"] == ip:
            return side
    raise RuntimeError(f"no arm with IP {ip} in {PROFILE.name}")


def arm_for_gripper_port(port: str) -> str:
    for side, binding in _profile()["arms"].items():
        if binding["gripper_port"] == port:
            return side
    raise RuntimeError(f"no arm with gripper port {port} in {PROFILE.name}")


# -- arm -------------------------------------------------------------------------------------------

def arm_state(side: str, passive: bool) -> dict[str, Any]:
    reply = RPC(provider("arm", side), ARM + "state", passive=passive)
    if not reply.ok:
        raise RuntimeError(reply.message)
    return json.loads(reply.detail_json)


def passive_state(ip: str) -> dict[str, Any]:
    """chem_demo.bottle_observation.read_passive_robot_state through the arm primitive."""
    return arm_state(arm_for_ip(ip), passive=True)


def dashboard(side: str, name: str, *args: int) -> str:
    reply = RPC(provider("arm", side), ARM + "dashboard", name=name, args=[int(a) for a in args])
    if not reply.ok:
        raise RuntimeError(f"{name} on {side}: {reply.message}")
    return reply.reply


class RemoteDashboard:
    """The DobotApiDashboard methods the demo calls, sent to the arm primitive."""

    NAMES = ("EnableRobot", "DisableRobot", "ClearError", "PowerOn", "StopScript", "SpeedFactor", "SpeedJ",
             "AccJ", "SpeedL", "AccL", "CP", "Tool", "User", "GetErrorID")

    def __init__(self, side: str):
        self.side = side

    def __getattr__(self, name: str):
        if name not in self.NAMES:
            raise AttributeError(f"dashboard.{name} is not available through Robonix")
        return lambda *args: dashboard(self.side, name, *args)

    def sendRecvMsg(self, command: str) -> str:
        raise RuntimeError(f"raw dashboard command {command!r} is not available through Robonix")

    def close(self) -> None:
        pass


class RemoteMotion:
    """Motion goes through RobonixLiveDriver._send_motion_unlocked; nothing else may use port 30003."""

    def __init__(self, side: str):
        self.side = side

    def __getattr__(self, name: str):
        raise RuntimeError(f"motion.{name} (port 30003) is not available through Robonix")

    def close(self) -> None:
        pass


class RemoteGripper:
    """The DobotGripper methods LiveDriver uses, sent to the gripper primitive."""

    def __init__(self, side: str):
        self.side = side

    def _servo(self, **fields):
        reply = RPC(provider("gripper", self.side), GRIPPER_SERVO, **fields)
        if not reply.ok:
            raise ValueError(reply.message)
        return reply

    def get_current_position(self) -> int:
        return int(self._servo(op="read").position)

    def move(self, position: int, speed: int, force: int):
        reply = self._servo(op="move", position=int(position), speed=int(speed), force=int(force))
        return reply.comm_result, reply.servo_error

    def disconnect(self) -> None:
        pass


def read_gripper_position(port_name: str) -> dict[str, Any]:
    """chem_demo.bottle_observation.read_gripper_position through the gripper primitive."""
    side = arm_for_gripper_port(port_name)
    reply = RPC(provider("gripper", side), GRIPPER_SERVO, op="read_passive")
    if not reply.ok:
        raise RuntimeError(reply.message)
    return {"position": int(reply.position), "raw_position": int(reply.raw_position),
            "source": f"read-only Feetech ReadPos via {provider('gripper', side)}"}


_FRAME = re.compile(r"^(MovL|JointMovJ)\(([^()]*)\)$")


def _remote_driver_class():
    from task_skills.chemistry.driver import LiveDriver, _ArmRig

    class RobonixLiveDriver(LiveDriver):
        """LiveDriver whose sockets and serial port live in the Robonix primitives."""

        def _rig(self, arm, profile, *, with_motion=True):
            rig = self._rigs.get(arm)
            if rig is None:
                rig = self._rigs[arm] = _ArmRig(arm, profile["arms"][arm]["ip"])
            if rig.dashboard is None:
                rig.dashboard = RemoteDashboard(arm)
            if with_motion and rig.motion is None:
                rig.motion = RemoteMotion(arm)
            return rig

        def _gripper(self, rig, profile):
            if rig.gripper is None:
                rig.gripper = RemoteGripper(rig.arm)
            return rig.gripper

        def _dashboard_command_unlocked(self, rig, command, label):
            raise RuntimeError(f"{label}: raw dashboard command {command!r} is not available through Robonix")

        def _read_state(self, rig):
            return arm_state(rig.arm, passive=False)

        def _forward_solution(self, rig, joints, profile):
            reply = RPC(provider("arm", rig.arm), ARM + "kinematics", op="forward",
                        values=[float(v) for v in joints])
            if not reply.ok:
                raise RuntimeError(reply.message)
            return {"xyz": list(reply.values[:3]), "rpy": list(reply.values[3:])}

        def _inverse_solution(self, rig, xyz, rpy, seed, profile):
            reply = RPC(provider("arm", rig.arm), ARM + "kinematics", op="inverse",
                        values=[float(v) for v in (*xyz, *rpy)], seed=[float(v) for v in seed])
            if not reply.ok:
                raise RuntimeError(reply.message)
            return list(reply.values)

        def _send_motion_unlocked(self, rig, command, label):
            self._require_live(label)
            match = _FRAME.match(command)
            if match is None:
                raise RuntimeError(f"{label}: {command!r} is not a MovL/JointMovJ frame; not sent through Robonix")
            values = [float(v) for v in match.group(2).split(",")]
            reply = RPC(provider("arm", rig.arm), ARM + "move", kind=match.group(1), values=values)
            if not reply.acknowledged:
                raise RuntimeError(f"{label} on {rig.arm}: {reply.message or reply.raw_reply!r}; no blind retry")
            if reply.command != command:
                raise RuntimeError(f"{label} on {rig.arm}: primitive sent {reply.command!r}, stage built {command!r}")
            return {"command": command, "expected_ack": f"0,{{}},{command};", "raw_reply": reply.raw_reply,
                    "result": "acknowledged", "via": provider("arm", rig.arm)}

    return RobonixLiveDriver


_DRIVER_CLASS = None


def remote_driver_class():
    global _DRIVER_CLASS
    if _DRIVER_CLASS is None:
        _DRIVER_CLASS = _remote_driver_class()
    return _DRIVER_CLASS


def stop_arms(sides: Sequence[str] = ("left", "right")) -> dict[str, str]:
    """StopScript on each arm (used when the skill cancels a run)."""
    out = {}
    for side in sides:
        try:
            out[side] = dashboard(side, "StopScript")
        except Exception as error:  # noqa: BLE001 - try every arm
            out[side] = f"{type(error).__name__}: {error}"
    return out


# -- cameras ---------------------------------------------------------------------------------------

def camera_role(serial: str) -> str:
    from chem_demo.cameras import load_roles
    for role, value in load_roles().items():
        if value == serial:
            return role
    raise RuntimeError(f"RealSense {serial} has no role in camera_roles.json")


def _image(message) -> np.ndarray | None:
    if not message.height:
        return None
    dtype, channels = {"bgr8": (np.uint8, 3), "16UC1": (np.uint16, 1), "32FC1": (np.float32, 1)}[message.encoding]
    array = np.frombuffer(message.data, dtype=dtype)
    shape = (message.height, message.width, channels) if channels > 1 else (message.height, message.width)
    return array.reshape(shape).copy()


def camera_frame(role: str, mode: str, timeout: float = 90.0, **fields):
    reply = RPC(provider("camera", role), CAMERA + "frame", timeout=timeout, mode=mode, **fields)
    if not reply.ok:
        raise RuntimeError(reply.message)
    return _image(reply.color), _image(reply.depth), json.loads(reply.metadata_json or "{}")


def camera_stream(role: str, action: str, mode: str = "stream", warmup: int = 0) -> dict:
    reply = RPC(provider("camera", role), CAMERA + "stream", action=action, mode=mode, warmup=warmup)
    if not reply.ok:
        raise RuntimeError(reply.message)
    return json.loads(reply.info_json or "{}")


def grab_realsense(serial: str, width: int, height: int, warmup: int, fps: int, depth: bool):
    color, depth_mm, meta = camera_frame(camera_role(serial), "oneshot", width=width, height=height,
                                         warmup=warmup, fps=fps, depth=depth)
    return color, depth_mm, meta.get("depth_scale_m_per_raw_unit")


def grab_c920(width: int, height: int, settle_s: float) -> np.ndarray:
    color, _, _ = camera_frame("front", "c920", width=width, height=height, settle_s=settle_s)
    return color


def top_reference_frame() -> np.ndarray:
    color, _, _ = camera_frame("top", "top_reference")
    return color


def close_cameras(roles: Sequence[str] = ("top", "left_wrist", "right_wrist")) -> None:
    """Release kept-open streams (a stage process used to free them by exiting)."""
    for role in roles:
        for mode in ("stream", "top_reference"):
            try:
                camera_stream(role, "close", mode)
            except Exception:  # noqa: BLE001 - nothing open, or the camera is gone: both fine here
                pass


class RobonixWristCamera:
    """LiveWristCamera's interface on a camera primitive's kept-open aligned RGB-D stream."""

    def __init__(self, serial: str, width: int = 848, height: int = 480, fps: int = 30, warmup: int = 30):
        self.serial, self.role = serial, camera_role(serial)
        self.width, self.height, self.fps, self.warmup = width, height, fps, warmup
        # Opening the stream here, like the real class does (warm-up before the first grab).
        self.grab(flush=0)
        info = camera_stream(self.role, "describe")
        intrinsics = info["intrinsics"]
        self.K = np.array(intrinsics["matrix_px"], float)
        self.distortion = list(intrinsics["distortion_coefficients"])
        self.depth_scale_m_per_raw_unit = float(info["depth_scale_m_per_raw_unit"])
        self.scale_mm = float(info["depth_scale_mm_per_raw_unit"])
        self._describe = {k: v for k, v in info.items() if k != "streaming"}
        self.streaming = True
        atexit.register(self.close)

    def describe(self) -> dict[str, Any]:
        return {**self._describe, "via": provider("camera", self.role)}

    def grab(self, flush: int = 4, *, require_fresh_pair: bool = False) -> dict[str, Any]:
        color, depth, meta = camera_frame(self.role, "stream", width=self.width, height=self.height, fps=self.fps,
                                          warmup=self.warmup, flush=flush, fresh_pair=require_fresh_pair)
        self.streaming = True
        return {"color": color, "depth": depth, "t": meta["t"], "capture_metadata": meta["capture_metadata"]}

    def pause(self) -> None:
        camera_stream(self.role, "pause")
        self.streaming = False

    def resume(self, warmup: int = 10) -> None:
        camera_stream(self.role, "resume", warmup=warmup)
        self.streaming = True

    def close(self) -> None:
        if self.streaming is not None:
            try:
                camera_stream(self.role, "close")
            except Exception:  # noqa: BLE001 - closing must not mask the real error
                pass
            self.streaming = False


class RemoteRecorder:
    """The subprocess.Popen surface run_full_flow / run_handoff use for the C920 ffmpeg recorder."""

    def __init__(self, path: Path, progress: Path, width: int = 1280, height: int = 720, fps: int = 30):
        self.returncode = None
        self._call("start", path=str(path), progress_path=str(progress), width=width, height=height, fps=fps)

    def _call(self, action: str, **fields):
        reply = RPC(provider("camera", "front"), CAMERA + "record", timeout=40.0, action=action, **fields)
        if not reply.ok:
            raise RuntimeError(reply.message)
        if not reply.running and reply.return_code != -1:
            self.returncode = int(reply.return_code)
        return reply

    def poll(self):
        reply = self._call("poll")
        return None if reply.running else (self.returncode if self.returncode is not None else 0)

    def communicate(self, _input=None, timeout=None):
        self._call("stop")
        return None, None

    def kill(self) -> None:
        self._call("stop")

    def wait(self, timeout=None):
        return self.poll()
