#!/usr/bin/env python3
"""Robonix primitive for one Nova2 jaw: the in-memory mock or the real Feetech servo.

Every contract is gRPC. MCP would make the jaw a model-visible tool for Pilot; the deployment
exposes task-level skills to the model and keeps device commands to deterministic callers.
"""

import threading

import grpc

from robonix_api import Err, Ok
from nova2_provider import Nova2Primitive

import builtin_interfaces_pb2
import gripper_pb2
import nova2_pb2

from .model import MockGripper

gripper = Nova2Primitive(
    id="nova2_gripper",
    namespace="robonix/primitive/gripper",
)

_model_lock = threading.RLock()
_model = None          # MockGripper or FeetechJaw
_state_stop = threading.Event()
_state_stop.set()
_STATE_INTERVAL_S = 0.1


def _current_model():
    with _model_lock:
        return _model


def _dispatch(message_type, method_name: str, **kwargs):
    with _model_lock:
        if _model is None:
            return message_type(ok=False, message="gripper is not initialized")
        if not _model.is_active:
            return message_type(ok=False, message="gripper is inactive")
        return message_type(**getattr(_model, method_name)(**kwargs))


@gripper.grpc("robonix/primitive/gripper/info")
def info(_request, _context):
    """Describe the jaw: width range, configurable settings; contact is never sensed."""
    model = _current_model()
    if model is None:
        return gripper_pb2.GetGripperInfo_Response(ok=False, message="gripper is not initialized")
    return gripper_pb2.GetGripperInfo_Response(**model.info())


@gripper.grpc("robonix/primitive/gripper/open")
def open_jaws(request, _context):
    return _dispatch(gripper_pb2.Open_Response, "open", relative_speed=request.relative_speed)


@gripper.grpc("robonix/primitive/gripper/move")
def move_jaws(request, _context):
    return _dispatch(gripper_pb2.Move_Response, "move", opening_width_m=request.opening_width_m,
                     relative_speed=request.relative_speed)


@gripper.grpc("robonix/primitive/gripper/stop")
def stop_jaws(_request, _context):
    return _dispatch(gripper_pb2.Stop_Response, "stop")


@gripper.grpc("robonix/primitive/gripper/grip")
def grip_jaws(request, _context):
    return _dispatch(gripper_pb2.Grip_Response, "grip", relative_effort=request.relative_effort,
                     relative_speed=request.relative_speed,
                     expected_object_width_valid=request.expected_object_width_valid,
                     expected_object_width_m=request.expected_object_width_m)


@gripper.grpc("robonix/primitive/gripper/state",
              description="Stream jaw width and motion state. Contact remains UNKNOWN.")
def stream_state(_request, context):
    with _model_lock:
        if _state_stop.is_set() or _model is None or not _model.is_active:
            return
        stream_stop = _state_stop
    while context.is_active() and not stream_stop.is_set():
        with _model_lock:
            if _state_stop is not stream_stop or _model is None or not _model.is_active:
                return
            model = _model
        state = model.state()
        yield gripper_pb2.GripperState(
            opening_width_valid=state["opening_width_valid"],
            opening_width_m=state["opening_width_m"],
            grasp_state=state["grasp_state"],
            stamp=builtin_interfaces_pb2.Time(sec=state["stamp_sec"], nanosec=state["stamp_nanosec"]),
            motion_state=state["motion_state"],
        )
        if stream_stop.wait(_STATE_INTERVAL_S):
            return


@gripper.grpc("robonix/primitive/gripper/nova2/servo")
def servo(request, context):
    """Code-level jaw access (0..255) for the chem demo, whose grasps were tuned in these units."""
    model = _current_model()
    if model is None or not model.is_active:
        context.abort(grpc.StatusCode.FAILED_PRECONDITION, "gripper is not ACTIVE")
    if not hasattr(model, "servo_move"):
        context.abort(grpc.StatusCode.FAILED_PRECONDITION, "config.backend is 'sim': no servo")
    if request.op not in ("read", "read_passive", "move"):
        context.abort(grpc.StatusCode.INVALID_ARGUMENT, f"op must be read, read_passive or move, got {request.op!r}")
    if request.op == "move" and (not 0 <= request.position <= 255 or not 0 <= request.speed <= 100):
        context.abort(grpc.StatusCode.INVALID_ARGUMENT, "position must be 0..255 and speed 0..100")
    try:
        if request.op == "read":
            return nova2_pb2.GripperServo_Response(ok=True, position=model.read())
        if request.op == "read_passive":
            read = model.read_passive()
            return nova2_pb2.GripperServo_Response(ok=True, position=int(read["position"]),
                                                   raw_position=int(read.get("raw_position", -1)))
        comm, error = model.servo_move(request.position, request.speed, request.force)
        return nova2_pb2.GripperServo_Response(ok=True, comm_result=comm, servo_error=error)
    except Exception as exc:  # noqa: BLE001 - the stage sees the servo's own error text
        return nova2_pb2.GripperServo_Response(ok=False, message=f"{type(exc).__name__}: {exc}")


@gripper.on_init
def init(config: dict):
    """Select the side and backend: "sim" (default) or "feetech" (the profile's serial jaw)."""
    global _model
    _state_stop.set()
    with _model_lock:
        if _model is not None:
            _model.deactivate()
        _model = None
    unknown = set(config) - {"side", "backend", "profile", "jaw_open_mm"}
    if unknown:
        return Err(f"unsupported config key(s): {', '.join(sorted(unknown))}")
    side = config.get("side", "left")
    backend = config.get("backend", "sim")
    try:
        if backend == "sim":
            model = MockGripper(side=side, active=False)
        elif backend == "feetech":
            from .feetech import FeetechJaw
            model = FeetechJaw(side, config.get("profile") or None, float(config.get("jaw_open_mm", 91.6)))
        else:
            return Err("config.backend must be 'sim' or 'feetech'")
    except (AttributeError, TypeError, ValueError, OSError) as exc:
        return Err(str(exc))
    with _model_lock:
        _model = model
    return Ok()


@gripper.on_activate
def activate():
    global _state_stop
    with _model_lock:
        if _model is None:
            return Err("gripper is not initialized")
        _model.activate()
        _state_stop.set()
        _state_stop = threading.Event()
    return Ok()


@gripper.on_deactivate
def deactivate():
    """Stop state streams; the real backend also closes its serial port."""
    with _model_lock:
        if _model is not None:
            _model.deactivate()
        _state_stop.set()
    return Ok()


@gripper.on_shutdown
def shutdown():
    global _model
    with _model_lock:
        if _model is not None:
            _model.deactivate()
        _state_stop.set()
        _model = None
    return Ok()


if __name__ == "__main__":
    gripper.run()
