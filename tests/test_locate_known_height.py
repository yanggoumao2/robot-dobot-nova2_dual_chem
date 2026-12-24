"""locate_scene: when a vessel's free cylinder fit is replaced by a fit at its known height. Offline."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from chem_demo import locate


def seen(role, box):
    return SimpleNamespace(role=role, box=box, score=0.9, mask=np.ones((40, 40), np.uint8))


class KnownHeightTest(unittest.TestCase):
    def locate(self, detections, free_height, rms=1.0, pan_y=0.0):
        """The heights fit_cylinder was told to use (None = free fit), and the vessels reported."""
        fixed = []

        def fit(camera, mask, base_z, fixed_height=None):
            fixed.append(fixed_height)
            return np.array([-300.0, -388.0, fixed_height or free_height, 36.0]), rms, 1.0
        segmenter = SimpleNamespace(detect=lambda image: detections)
        with patch.object(locate, "fit_cylinder", fit), \
                patch.object(locate, "on_platform", lambda point: True), \
                patch.object(locate, "ground_point", lambda camera, box, z: np.array([-300.0, pan_y, z])), \
                patch.object(locate, "detect_in_crop", lambda *a, **k: [seen("beaker", [12, 12, 28, 28])]):
            report = locate.locate_scene(np.zeros((40, 40, 3), np.uint8), None, segmenter)
        return fixed, report["vessels"]

    def test_collapsed_fit_of_the_table_beaker_is_redone_at_its_height(self):
        # 12-24: h 10-39 mm on the 92 mm beaker dragged its axis 21-31 mm along the view ray
        for height, rms in ((10.0, 1.0), (39.0, 1.0), (115.0, 1.0), (92.0, 3.0)):
            fixed, vessels = self.locate([seen("beaker", [10, 10, 30, 30])], height, rms)
            self.assertEqual(fixed, [None, 92.0], (height, rms))
            self.assertEqual((vessels[0]["name"], vessels[0]["height"]), ("centre_beaker", 92.0))

    def test_good_fit_of_the_table_beaker_is_kept(self):
        fixed, vessels = self.locate([seen("beaker", [10, 10, 30, 30])], 88.0)
        self.assertEqual(fixed, [None])
        self.assertEqual(vessels[0]["height"], 88.0)

    def test_bottle_is_never_forced_to_a_beaker_height(self):
        fixed, vessels = self.locate([seen("bottle", [10, 10, 30, 30])], 150.0, rms=5.0)
        self.assertEqual(fixed, [None])
        self.assertEqual(vessels[0]["name"], "bottle")

    def test_pan_beakers_keep_their_own_height(self):
        for y, name in ((-400.0, "right_beaker"), (-700.0, "left_beaker")):
            fixed, vessels = self.locate([seen("balance", [10, 10, 30, 30])], 115.0, pan_y=y)
            self.assertEqual(fixed, [None, locate.PAN_BEAKER_HEIGHT])
            self.assertEqual(vessels[0]["name"], name)


if __name__ == "__main__":
    unittest.main()
