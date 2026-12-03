#!/usr/bin/env python3
"""Robonix primitive for one Nova2 bench camera (RealSense D405 by role, or the C920)."""

from __future__ import annotations

import json
import logging
import os
import threading

import grpc

from robonix_api import Err, Ok
from nova2_provider import Nova2Primitive

import camera_pb2
import nova2_pb2
import sensor_msgs_pb2

from .rig import REALSENSE_ROLES, FrontCamera, RealsenseCamera, image_message

camera = Nova2Primitive(id=os.environ.get("RBNX_INSTANCE_NAME", "nova2_camera"),
                        namespace="robonix/primitive/camera")
log = logging.getLogger("nova2_camera")
logging.basicConfig(level=logging.INFO, format="[nova2_camera] %(levelname)s %(message)s")

_lock = threading.RLock()
_device: RealsenseCamera | FrontCamera | None = None
_active = False


def _ready(context):
    with _lock:
        device, active = _device, _active
    if device is None or not active:
        context.abort(grpc.StatusCode.FAILED_PRECONDITION, "camera is not ACTIVE")
    return device


def _capture(device, request):
    if isinstance(device, FrontCamera):
        if request.mode != "c920":
            raise ValueError(f"the front camera serves mode 'c920', not {request.mode!r}")
        return device.frame(request.width, request.height, request.settle_s)
    if request.mode == "oneshot":
        return device.oneshot(request.width or 1280, request.height or 720, request.warmup or 20,
                              request.fps or 15, request.depth)
    if request.mode == "stream":
        return device.stream(request.width or 848, request.height or 480, request.fps or 30,
                             request.warmup or 30, request.flush, request.fresh_pair)
    if request.mode == "top_reference":
        return device.top_reference()
    raise ValueError(f"unknown mode {request.mode!r}")


@camera.grpc("robonix/primitive/camera/nova2/frame")
def frame(request, context):
    device = _ready(context)
    try:
        color, depth, metadata = _capture(device, request)
    except Exception as error:  # noqa: BLE001 - the stage reports the camera's own error
        return nova2_pb2.CameraFrame_Response(ok=False, message=f"{type(error).__name__}: {error}")
    return nova2_pb2.CameraFrame_Response(ok=True, color=image_message(sensor_msgs_pb2, color),
                                          depth=image_message(sensor_msgs_pb2, depth),
                                          metadata_json=json.dumps(metadata, default=float))


@camera.grpc("robonix/primitive/camera/nova2/stream")
def stream(request, context):
    device = _ready(context)
    try:
        if isinstance(device, FrontCamera):
            raise ValueError("the front camera keeps no stream")
        info = device.control(request.action, request.mode or "stream", request.warmup)
    except Exception as error:  # noqa: BLE001
        return nova2_pb2.CameraStream_Response(ok=False, message=f"{type(error).__name__}: {error}")
    return nova2_pb2.CameraStream_Response(ok=True, info_json=json.dumps(info, default=float))


@camera.grpc("robonix/primitive/camera/nova2/record")
def record(request, context):
    device = _ready(context)
    try:
        if not isinstance(device, FrontCamera):
            raise ValueError("only the front camera records")
        state = device.record(request.action, request.path, request.progress_path, request.width,
                              request.height, request.fps)
    except Exception as error:  # noqa: BLE001
        return nova2_pb2.CameraRecord_Response(ok=False, return_code=-1, message=f"{type(error).__name__}: {error}")
    return nova2_pb2.CameraRecord_Response(ok=True, **state)


@camera.grpc("robonix/primitive/camera/snapshot")
def snapshot(_request, context):
    """Standard single colour frame: 1280x720 for a D405, 1920x1080 for the C920."""
    device = _ready(context)
    try:
        if isinstance(device, FrontCamera):
            color, _, _ = device.frame(1920, 1080, 2.0)
        else:
            color, _, _ = device.oneshot(1280, 720, 20, 15, False)
    except Exception as error:  # noqa: BLE001
        context.abort(grpc.StatusCode.UNAVAILABLE, f"{type(error).__name__}: {error}")
    return camera_pb2.GetCameraImage_Response(image=image_message(sensor_msgs_pb2, color))


@camera.on_init
def init(config: dict):
    global _device
    role = config.get("role")
    unknown = set(config) - {"role"}
    if unknown:
        return Err(f"unsupported config key(s): {', '.join(sorted(unknown))}")
    try:
        device = FrontCamera() if role == "front" else RealsenseCamera(role) if role in REALSENSE_ROLES else None
    except Exception as error:  # noqa: BLE001 - e.g. camera_roles.json missing the role
        return Err(f"camera role {role!r}: {error}")
    if device is None:
        return Err(f"config.role must be one of {', '.join(REALSENSE_ROLES)}, front")
    with _lock:
        if _device is not None:
            _device.close_all()
        _device = device
    log.info("initialized role=%s", role)
    return Ok()


@camera.on_activate
def activate():
    global _active
    with _lock:
        if _device is None:
            return Err("camera must be initialized before activation")
        _active = True
    return Ok()


@camera.on_deactivate
def deactivate():
    global _active
    with _lock:
        _active = False
        if _device is not None:
            _device.close_all()
    return Ok()


@camera.on_shutdown
def shutdown():
    return deactivate()


if __name__ == "__main__":
    camera.run()
