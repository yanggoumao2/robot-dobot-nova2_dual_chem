"""The synthetic calibration fixture is usable by tests and refused everywhere else."""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from chem_demo.camera_drift import load_corrected_camera
from vision_pick.cup_locate import ALLOW_SYNTHETIC_ENV, is_synthetic, load_camera

SYNTHETIC = Path(__file__).resolve().parent / "fixtures" / "synthetic_calibration"


class SyntheticCalibrationTests(unittest.TestCase):
    def test_marked_synthetic(self):
        self.assertTrue(is_synthetic(SYNTHETIC))

    def test_refused_without_explicit_permission(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(ALLOW_SYNTHETIC_ENV, None)
            with self.assertRaisesRegex(RuntimeError, "合成"):
                load_camera(SYNTHETIC, "left")
            with self.assertRaisesRegex(RuntimeError, "合成"):
                load_corrected_camera(SYNTHETIC, "right")

    def test_allowed_by_the_test_switch_without_the_bench_drift_correction(self):
        with mock.patch.dict(os.environ, {ALLOW_SYNTHETIC_ENV: "1"}):
            corrected = load_corrected_camera(SYNTHETIC, "left")
        plain = load_camera(SYNTHETIC, "left", allow_synthetic=True)
        np.testing.assert_array_equal(corrected.T_base_camera, plain.T_base_camera)

    def test_camera_looks_down_on_the_left_work_area_centre(self):
        camera = load_camera(SYNTHETIC, "left", allow_synthetic=True)
        np.testing.assert_allclose(camera.project(np.array([[265.0, -390.0, 377.49]])), [[640.0, 360.0]], atol=1e-6)


if __name__ == "__main__":
    unittest.main()
