"""Robonix mock arm primitive backed by the pure Python model."""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from typing import NoReturn

import grpc
from google.protobuf.empty_pb2 import Empty

import nova2_pb2  # type: ignore
import sensor_msgs_pb2  # type: ignore
from nova2_provider import Nova2Primitive
from robonix_api import Err, Ok
from nova2_arm.model import ArmModel, ArmSettings, CommandValidationError, JointStateFrame

primitive = Nova2Primitive(id="nova2_arm", namespace="robonix/primitive/arm")
log = logging.getLogger("nova2_arm")
logging.basicConfig(level=logging.INFO, format="[nova2_arm] %(levelname)s %(message)s")

_guard = threading.RLock()
_activation_stop = threading.Event()
_activation_stop.set()
_activation_generation = 0
_model: ArmModel | None = None
_settings: ArmSettings | None = None
_active = False
# Real controller when config.backend == "dobot"; sockets open on the first request.
_rig = None


def _abort(context, status: grpc.StatusCode, message: str) -> NoReturn:
    context.abort(status, message)
    raise RuntimeError(message)


def _joint_state_message(frame: JointStateFrame):
    """Convert a pure model snapshot into the generated standard JointState."""
    message = sensor_msgs_pb2.JointState()
    now_ns = time.time_ns()
    message.header.stamp.sec, message.header.stamp.nanosec = divmod(now_ns, 1_000_000_000)
    message.name.extend(frame.name)
    message.position.extend(frame.position)
    message.velocity.extend(frame.velocity)
    message.effort.extend(frame.effort)
    return message


@primitive.grpc("robonix/primitive/arm/joint_command")
def joint_command(commands, context):
    """Accept complete six-joint position targets from a client stream.

    Every frame is validated before any of its positions are applied. If a
    later frame is invalid, earlier accepted frames remain applied.
    """
    global _activation_generation
    with _guard:
        if not _active or _model is None:
            _abort(
                context,
                grpc.StatusCode.FAILED_PRECONDITION,
                "arm is not ACTIVE",
            )
        generation = _activation_generation

    accepted = 0
    for command in commands:
        if not context.is_active():
            return Empty()
        with _guard:
            if (
                not _active
                or _model is None
                or generation != _activation_generation
            ):
                _abort(
                    context,
                    grpc.StatusCode.FAILED_PRECONDITION,
                    "arm lifecycle changed during joint_command stream",
                )
            try:
                if _rig is not None:
                    _command_real_joints(command)
                else:
                    _model.apply_joint_state(command)
            except (CommandValidationError, ValueError) as error:
                _abort(context, grpc.StatusCode.INVALID_ARGUMENT, str(error))
            except RuntimeError as error:
                _abort(context, grpc.StatusCode.ABORTED, str(error))
        accepted += 1

    with _guard:
        if not _active or generation != _activation_generation:
            _abort(
                context,
                grpc.StatusCode.FAILED_PRECONDITION,
                "arm lifecycle changed during joint_command stream",
            )

    if accepted == 0:
        _abort(
            context,
            grpc.StatusCode.INVALID_ARGUMENT,
            "joint_command stream must contain at least one JointState",
        )
    return Empty()


@primitive.grpc("robonix/primitive/arm/joint_states")
def joint_states(_request, context):
    """Stream the six modeled positions while this arm instance is ACTIVE."""
    with _guard:
        if not _active or _model is None:
            _abort(
                context,
                grpc.StatusCode.FAILED_PRECONDITION,
                "arm is not ACTIVE",
            )
        generation = _activation_generation
        stop_event = _activation_stop

    while context.is_active() and not stop_event.is_set():
        with _guard:
            if (
                not _active
                or _model is None
                or _settings is None
                or generation != _activation_generation
            ):
                return
            period_s = 1.0 / _settings.feedback_rate_hz
            rig = _rig
            frame = None if rig is not None else _model.feedback()
        if rig is not None:
            try:
                frame = _real_joint_frame(rig)
            except Exception as error:  # noqa: BLE001 - report and end this stream
                _abort(context, grpc.StatusCode.UNAVAILABLE, f"30004 feedback: {error}")

        if stop_event.is_set():
            return
        yield _joint_state_message(frame)
        if stop_event.wait(period_s):
            return


@primitive.on_init
def init(config: dict):
    """Validate this instance and seed feedback from the repository home pose."""
    global _model, _settings, _active, _activation_stop, _activation_generation
    try:
        settings = ArmSettings.from_mapping(config)
        if settings.backend == "dobot":
            from nova2_arm.dobot_rig import DobotArmRig  # noqa: F401 - fail init, not first call
        model = ArmModel(settings.side)
    except (TypeError, ValueError, RuntimeError, OSError) as error:
        return Err(str(error))

    with _guard:
        _activation_stop.set()
        _activation_stop = threading.Event()
        _activation_stop.set()
        _activation_generation += 1
        _model = model
        _settings = settings
        _active = False
        _replace_rig(settings)

    log.info(
        "initialized side=%s joints=%s rate=%.1f Hz",
        settings.side,
        ", ".join(model.name),
        settings.feedback_rate_hz,
    )
    return Ok()


@primitive.on_activate
def activate():
    """Allow commands and state streams after lifecycle activation."""
    global _active, _activation_stop, _activation_generation
    with _guard:
        if _model is None or _settings is None:
            return Err("arm must be initialized before activation")
        _activation_stop.set()
        _activation_stop = threading.Event()
        _activation_generation += 1
        _active = True
    return Ok()


@primitive.on_deactivate
def deactivate():
    """Stop accepting commands, wake streams from this activation, close controller sockets."""
    global _active, _activation_generation
    with _guard:
        _active = False
        _activation_generation += 1
        _activation_stop.set()
        if _rig is not None:
            _rig.close()
    return Ok()


@primitive.on_shutdown
def shutdown():
    """Stop feedback streams and close the controller sockets before the process exits."""
    global _active, _activation_generation
    with _guard:
        _active = False
        _activation_generation += 1
        _activation_stop.set()
        _replace_rig(None)
    return Ok()


# -- real controller ---------------------------------------------------------------------------

def _replace_rig(settings: ArmSettings | None) -> None:
    global _rig
    old, _rig = _rig, None
    if old is not None:
        old.close()
    if settings is not None and settings.backend == "dobot":
        from nova2_arm.dobot_rig import DobotArmRig
        _rig = DobotArmRig(settings.side, settings.profile)


def _command_real_joints(command) -> None:
    """Standard joint_command on the real arm: one JointMovJ per frame, radians in."""
    names = tuple(command.name)
    if names != _model.name or len(command.position) != 6:
        raise CommandValidationError(f"JointState must name exactly {', '.join(_model.name)} in order")
    reply = _rig.move("JointMovJ", [math.degrees(value) for value in command.position])
    if reply.get("result") != "acknowledged":
        raise RuntimeError(f"JointMovJ not acknowledged: {reply}")


def _real_joint_frame(rig) -> JointStateFrame:
    values = rig.joint_feedback()
    return JointStateFrame(name=_model.name,
                           position=tuple(math.radians(v) for v in values["q_actual"]),
                           velocity=tuple(math.radians(v) for v in values["qd_actual"]))


def _real(context):
    """The controller for a nova2 contract call, or abort when this instance is simulated/inactive."""
    with _guard:
        rig, active = _rig, _active
    if not active:
        _abort(context, grpc.StatusCode.FAILED_PRECONDITION, "arm is not ACTIVE")
    if rig is None:
        _abort(context, grpc.StatusCode.FAILED_PRECONDITION, "config.backend is 'sim': no controller")
    return rig


@primitive.grpc("robonix/primitive/arm/nova2/state")
def nova2_state(request, context):
    """Controller state: dashboard reads, or a passive 30004 packet when request.passive."""
    rig = _real(context)
    try:
        state = rig.state(bool(request.passive))
    except Exception as error:  # noqa: BLE001 - the caller gets the controller's reason
        return nova2_pb2.ArmState_Response(ok=False, message=f"{type(error).__name__}: {error}")
    return nova2_pb2.ArmState_Response(ok=True, mode=int(state["mode"]), joints=state["joints"],
                                       pose=state["pose"], detail_json=json.dumps(state))


@primitive.grpc("robonix/primitive/arm/nova2/dashboard")
def nova2_dashboard(request, context):
    rig = _real(context)
    try:
        reply = rig.dashboard(request.name, list(request.args))
    except ValueError as error:
        _abort(context, grpc.StatusCode.INVALID_ARGUMENT, str(error))
    except Exception as error:  # noqa: BLE001
        return nova2_pb2.ArmDashboard_Response(ok=False, message=f"{type(error).__name__}: {error}")
    return nova2_pb2.ArmDashboard_Response(ok=True, reply=reply)


@primitive.grpc("robonix/primitive/arm/nova2/kinematics")
def nova2_kinematics(request, context):
    rig = _real(context)
    try:
        values = rig.kinematics(request.op, list(request.values), list(request.seed))
    except Exception as error:  # noqa: BLE001 - an unreachable pose is an answer, not a fault
        return nova2_pb2.ArmKinematics_Response(ok=False, message=str(error))
    return nova2_pb2.ArmKinematics_Response(ok=True, values=values)


@primitive.grpc("robonix/primitive/arm/nova2/move")
def nova2_move(request, context):
    rig = _real(context)
    try:
        reply = rig.move(request.kind, list(request.values))
    except ValueError as error:
        _abort(context, grpc.StatusCode.INVALID_ARGUMENT, str(error))
    except Exception as error:  # noqa: BLE001
        return nova2_pb2.ArmMove_Response(acknowledged=False, message=str(error))
    return nova2_pb2.ArmMove_Response(acknowledged=reply.get("result") == "acknowledged",
                                      command=reply.get("command", ""), raw_reply=reply.get("raw_reply", ""))


def main() -> int:
    primitive.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
