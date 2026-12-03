"""One bench camera behind the camera primitive: a RealSense D405 by role, or the C920.

This process is the only one that opens the device. Capture code is the chem demo's own
(chem_demo.cameras, chem_demo.wrist_camera, the top-reference remap of run_neck_pick.Cameras),
so frames reach the stages exactly as before. One device holds at most one pipeline: a request
for another configuration closes the current one first. Stage processes used to release
everything on exit; here the skill closes the streams after each stage.
"""

from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

REALSENSE_ROLES = ("top", "left_wrist", "right_wrist")


class RealsenseCamera:
    def __init__(self, role: str):
        from chem_demo.cameras import load_roles

        self.role = role
        self.serial = load_roles()[role]
        self.lock = threading.RLock()
        self.wrist = None          # LiveWristCamera for mode "stream"
        self.wrist_config = None
        self.top = None            # rs.pipeline for mode "top_reference"
        self.top_to_reference = None

    # -- one pipeline per device ---------------------------------------------------------------

    def _close_stream(self) -> None:
        wrist, self.wrist, self.wrist_config = self.wrist, None, None
        if wrist is not None:
            wrist.close()

    def _close_top(self) -> None:
        top, self.top = self.top, None
        if top is not None:
            try:
                top.stop()
            except RuntimeError:
                pass

    def close_all(self) -> None:
        with self.lock:
            self._close_stream()
            self._close_top()

    # -- modes ---------------------------------------------------------------------------------

    def oneshot(self, width: int, height: int, warmup: int, fps: int, depth: bool):
        from chem_demo.cameras import grab_realsense

        with self.lock:
            self.close_all()
            color, depth_mm, scale = grab_realsense(self.serial, width=width, height=height, warmup=warmup,
                                                    fps=fps, depth=depth)
        return color, depth_mm, {"depth_scale_m_per_raw_unit": scale}

    def stream(self, width: int, height: int, fps: int, warmup: int, flush: int, fresh_pair: bool):
        from chem_demo.wrist_camera import LiveWristCamera

        with self.lock:
            wanted = (width, height, fps)
            if self.wrist is None or self.wrist_config != wanted:
                self.close_all()
                self.wrist = LiveWristCamera(self.serial, width=width, height=height, fps=fps, warmup=warmup)
                self.wrist_config = wanted
            frame = self.wrist.grab(flush=flush, require_fresh_pair=fresh_pair)
        return frame["color"], frame["depth"], {"t": frame["t"], "capture_metadata": frame["capture_metadata"]}

    def top_reference(self):
        """The overhead colour frame on the calibrated 1280x720 grid, rotated like run_neck_pick.Cameras."""
        import cv2
        import pyrealsense2 as rs
        from chem_demo.cameras import TOP_ROTATE_180

        with self.lock:
            if self.top is None:
                self._close_stream()
                stream, config = rs.pipeline(), rs.config()
                config.enable_device(self.serial)
                config.enable_stream(rs.stream.color, 848, 480, rs.format.bgr8, 15)  # shared hub: 15 fps
                active = stream.start(config)
                try:
                    low = active.get_stream(rs.stream.color).as_video_stream_profile().get_intrinsics()
                    calibrated_mode = next(profile.as_video_stream_profile()
                                           for sensor in active.get_device().query_sensors()
                                           for profile in sensor.get_stream_profiles()
                                           if profile.stream_type() == rs.stream.color
                                           and profile.format() == rs.format.bgr8
                                           and profile.as_video_stream_profile().width() == 1280
                                           and profile.as_video_stream_profile().height() == 720)
                    high = calibrated_mode.get_intrinsics()
                    if low.model != high.model or not np.allclose(low.coeffs, high.coeffs, atol=1e-6):
                        raise ValueError("顶部相机两种分辨率的畸变模型不一致")
                    sx, sy = high.fx / low.fx, high.fy / low.fy
                    self.top_to_reference = np.float32([[sx, 0, high.ppx - sx * low.ppx],
                                                        [0, sy, high.ppy - sy * low.ppy]])
                    for _ in range(4):
                        stream.wait_for_frames(5000)
                except BaseException:
                    stream.stop()
                    raise
                self.top = stream
            try:
                self.top.wait_for_frames(5000)
                image = np.asanyarray(self.top.wait_for_frames(5000).get_color_frame().get_data()).copy()
            except RuntimeError as error:
                if "didn't arrive" not in str(error):
                    raise
                # same single reopen as run_neck_pick.Cameras.top_frame (3 D405s share one USB hub)
                self._close_top()
                return self.top_reference()
        image = cv2.warpAffine(image, self.top_to_reference, (1280, 720))
        return (cv2.rotate(image, cv2.ROTATE_180) if TOP_ROTATE_180 else image), None, {}

    # -- stream control ------------------------------------------------------------------------

    def control(self, action: str, mode: str, warmup: int) -> dict[str, Any]:
        with self.lock:
            if mode == "top_reference":
                if action in ("pause", "close"):
                    self._close_top()
                    return {"open": False}
                raise ValueError(f"top_reference supports pause/close, not {action!r}")
            if action == "close":
                self._close_stream()
                return {"open": False}
            if self.wrist is None:
                raise ValueError(f"{action}: no stream is open on {self.role}")
            if action == "describe":
                return {**self.wrist.describe(), "streaming": self.wrist.streaming}
            if action == "pause":
                self.wrist.pause()
            elif action == "resume":
                self.wrist.resume(warmup=warmup or 10)
            else:
                raise ValueError(f"unknown stream action {action!r}")
            return {"streaming": self.wrist.streaming}


class FrontCamera:
    """The C920: single frames, and the flow recording (ffmpeg, same command as run_handoff)."""

    def __init__(self):
        self.lock = threading.RLock()
        self.recorder: subprocess.Popen | None = None

    def frame(self, width: int, height: int, settle_s: float):
        from chem_demo.cameras import grab_c920

        with self.lock:
            if self.recorder is not None and self.recorder.poll() is None:
                raise RuntimeError("C920 is recording; no single frames until the recording stops")
            return grab_c920(width=width or 1920, height=height or 1080, settle_s=settle_s or 2.0), None, {}

    def record(self, action: str, path: str, progress: str, width: int, height: int, fps: int) -> dict[str, Any]:
        from chem_demo.cameras import c920_input, ffmpeg_exe

        with self.lock:
            if action == "start":
                if self.recorder is not None and self.recorder.poll() is None:
                    raise RuntimeError("a recording is already running")
                ffmpeg = ffmpeg_exe()
                if ffmpeg is None:
                    raise RuntimeError("找不到 ffmpeg，无法录像")
                Path(path).parent.mkdir(parents=True, exist_ok=True)
                self.recorder = subprocess.Popen(
                    [ffmpeg, "-hide_banner", "-loglevel", "error", "-progress", progress,
                     *c920_input(width or 1280, height or 720, fps or 30),
                     "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-y", path],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif action == "stop" and self.recorder is not None:
                try:
                    self.recorder.communicate(b"q", timeout=20)   # ffmpeg closes the file cleanly on "q"
                except Exception:  # noqa: BLE001
                    self.recorder.kill()
                    self.recorder.wait(5)
            elif action not in ("poll", "stop"):
                raise ValueError(f"unknown record action {action!r}")
            code = None if self.recorder is None else self.recorder.poll()
            return {"running": self.recorder is not None and code is None,
                    "return_code": -1 if code is None else int(code)}

    def close_all(self) -> None:
        self.record("stop", "", "", 0, 0, 0)


def image_message(sensor_msgs_pb2, array: np.ndarray | None):
    """numpy image -> sensor_msgs/Image (bgr8, 16UC1 or 32FC1); None -> an empty Image."""
    message = sensor_msgs_pb2.Image()
    if array is None:
        return message
    array = np.ascontiguousarray(array)
    now = time.time_ns()
    message.header.stamp.sec, message.header.stamp.nanosec = divmod(now, 1_000_000_000)
    message.height, message.width = int(array.shape[0]), int(array.shape[1])
    if array.dtype == np.uint8 and array.ndim == 3 and array.shape[2] == 3:
        message.encoding = "bgr8"
    elif array.dtype == np.uint16 and array.ndim == 2:
        message.encoding = "16UC1"
    elif array.dtype == np.float32 and array.ndim == 2:
        message.encoding = "32FC1"
    else:
        raise ValueError(f"unsupported image {array.dtype} {array.shape}")
    message.is_bigendian = 0
    message.step = int(array.strides[0])
    message.data = array.tobytes()
    return message
