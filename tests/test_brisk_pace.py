"""Which moves of the bottle and beaker stages run at the faster pace (Kunyu 12-24), and which must not."""

from __future__ import annotations

import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from chem_demo import run_beaker_lift, run_handoff, run_pour
from chem_demo.run_neck_pick import NeckArm
from tests import test_handoff_cycle as handoff


class Paced:
    """Mixin for fake arms: NeckArm's brisk/pace interface, remembering whether it is on."""

    on = False

    def pace(self, on):
        self.on = on

    @contextmanager
    def brisk(self):
        self.pace(True)
        yield
        self.pace(False)


class NeckArmPaceTest(unittest.TestCase):
    def arm(self, percent):
        arm = NeckArm.__new__(NeckArm)
        arm.sent, arm.rig, arm.speed, arm.brisk_percent = [], object(), 16, percent
        arm.driver = SimpleNamespace(_configure_speed=lambda rig, v, linear: arm.sent.append((v, linear)))
        return arm

    def test_brisk_then_back_to_the_normal_speed(self):
        arm = self.arm(NeckArm.BRISK_PERCENT)
        with arm.brisk():
            self.assertEqual(arm.sent, [(25, True)])
        self.assertEqual(arm.sent, [(25, True), (16, True)])

    def test_recovery_and_reset_arms_send_nothing(self):
        self.assertIsNone(NeckArm.brisk_percent)
        arm = self.arm(None)
        with arm.brisk():
            pass
        self.assertEqual(arm.sent, [])


class HandoffPaceTest(unittest.TestCase):
    def test_only_the_carry_and_the_long_joint_move_are_brisk(self):
        moves = []

        class Arm(Paced, handoff.Arm):
            def move(self, xyz, rpy, joints):
                moves.append((self.name, "line", self.on))
                return super().move(xyz, rpy, joints)

            def move_joint(self, xyz, rpy, joints):
                moves.append((self.name, "joint", self.on))
                return super().move(xyz, rpy, joints)

        real = handoff.waypoint
        with patch.object(handoff, "Arm", Arm), \
                patch.object(handoff, "waypoint", lambda arm, name, xyz, rpy, kind="move":
                             real(arm, name, xyz, rpy, "joint_approach" if kind == "rotate" else kind)):
            cycle, left, right, _events = handoff.build()
            self.assertTrue(cycle.run()["result"]["success"])
        self.assertEqual([m for m in moves if m[0] == "left"], [("left", "line", True)] * 2)
        right_moves = [m for m in moves if m[0] == "right"]
        self.assertEqual(right_moves[0], ("right", "joint", True))
        self.assertGreater(len(right_moves), 3)                       # standoff, approach, contact, down check
        self.assertEqual({m[1:] for m in right_moves[1:]}, {("line", False)})
        self.assertFalse(left.on or right.on)

    def test_retreat_backs_off_the_bottle_slowly_then_joint_move_brisk(self):
        moves = []

        class Arm(Paced):
            def read(self):
                return {"pose": [0.0] * 6}

            def move(self, xyz, rpy, joints):
                moves.append(("line", self.on))

            def move_joint(self, xyz, rpy, joints):
                moves.append(("joint", self.on))

            def wait(self, *args, **kwargs):
                moves.append(("wait", self.on))

        def w(i, kind):
            return {"name": str(i), "xyz": [i, 0, 0], "rpy": [0, 0, 0], "joints": [0] * 6, "step_kind": kind}

        with patch.object(run_handoff, "_stop_key", lambda: False):
            run_handoff._retreat_right(Arm(), [w(3, "approach"), w(2, "approach"), w(1, "joint_approach"), w(0, "start")])
        self.assertEqual(moves, [("line", False), ("wait", False), ("joint", True), ("wait", True)])


class BottlePourPaceTest(unittest.TestCase):
    def test_tilting_is_never_brisk_and_the_way_back_speeds_up_once_upright(self):
        steps = [{"phase": "hold", "theta_deg": 0}]
        for name, thetas in (("lift", [0, 0]), ("transit", [0, 0]), ("pretilt", [20, 45]), ("down", [45]),
                             ("flow", [60]), ("pour", [80, 110, 115, 120])):
            steps += [{"phase": name, "theta_deg": t} for t in thetas]
        for i, s in enumerate(steps):
            s.update(index=i, xyz=[0, 0, i], rpy=[0, 0, 0], joints=[i] * 6)
        plan = SimpleNamespace(steps=steps, theta_max_deg=120.0, theta_pre_deg=45.0, flow_from_deg=60.0,
                               pivot_above_mm=60.0, lip_above_rim_mm=40.0, lip_xyz=[0, 0, 0], style="beaker")
        passed = []                                # (sample, brisk while the arm passes it)

        class Arm(Paced):
            rig = SimpleNamespace(dashboard=SimpleNamespace(CP=lambda v: "", SpeedFactor=lambda v: "",
                                                            SpeedJ=lambda v: "", AccJ=lambda v: ""))
            queue: list = []

            def move_joint(self, xyz, rpy, joints):
                self.queue.append(joints[0])

            def wait(self, xyz, rpy, joints, stop, progress=None, timeout_s=None):
                for j in self.queue:
                    passed.append((j, self.on))
                    if progress is not None:
                        progress({"joints": [j] * 6})
                self.at, self.queue = self.queue[-1], []

            def read(self):
                return {"pose": [0, 0, self.at, 0, 0, 0]}

            def gripper_position(self):
                return 180

        arm = Arm()
        with TemporaryDirectory() as tmp, patch("chem_demo.run_handoff._joint_speed", lambda a: None), \
                patch("chem_demo.run_neck_pick._stop_key", lambda: False), \
                patch("task_skills.chemistry.driver._reply_status", lambda reply: 0), \
                patch("task_skills.run_cartesian_jog._rotation_angle_deg", lambda a, b: 0.0), \
                patch("cv2.imwrite", lambda *a: True):
            self.assertTrue(run_pour.execute_pour(
                arm, SimpleNamespace(top_frame=lambda: None), plan, None, until=None, dwell_s=0.0, jaw=180,
                jaw_change_limit=8, directory=Path(tmp), outcome={}, front=lambda name: None))
        out, back = passed[:12], passed[12:]
        self.assertEqual(out, [(i, i <= 4) for i in range(1, 13)])     # lift + transit only
        # back: 11..5 are tilted samples; passing 5 (the last one) switches, so 4..0 run brisk
        self.assertEqual(back, [(i, i <= 4) for i in range(11, -1, -1)])
        self.assertFalse(arm.on)


class BeakerPaceTest(unittest.TestCase):
    NAMES = ("stage", "pre", "grasp", "hop", "lift", "rise", "over", "tilt", "down", "flow", "pour_mid", "pour")
    MOVES = {"stage": "joint", "tilt": "joint", "flow": "pivot", "pour_mid": "pivot", "pour": "pivot"}

    def run_pour(self, speed):
        legs = []

        class Arm(Paced):
            BRISK_PERCENT, brisk_percent = 25, None

            def pace(self, on):
                self.on = on and self.brisk_percent is not None

            def gripper_position(self):
                return 255

            def forward(self, joints):
                return {"xyz": [0, 0, 0]}

        class Mover:
            def __init__(self, arm, record, save, speed):
                self.arm, self.record = arm, record

            def straight(self, xyz, rpy, joints, label):
                legs.append((label, self.arm.on))

            joint = straight

            def path(self, samples, label):
                legs.append((label, self.arm.on))

            def grip(self, *args):
                legs.append(("grip", self.arm.on))

            def fast_joints(self, on):
                pass

        W = [{"name": n, "xyz": [0, 0, 0], "rpy": [0, 0, 0], "joints": [0] * 6, "move": self.MOVES.get(n, "line"),
              "samples": [{}, {}]} for n in self.NAMES]
        args = SimpleNamespace(until="pour", speed=speed, fast=True, look_only=False, beaker_diameter=55.0, dwell=0.0,
                               stay=False)
        plan = {"waypoints": W, "via_first": {"xyz": [0] * 3, "rpy": [0] * 3, "joints": [0] * 6, "frac": 0.35}}
        with patch.object(run_beaker_lift, "Mover", Mover), patch.object(run_beaker_lift, "snap", lambda *a: None), \
                patch.object(run_beaker_lift, "close_on_beaker", lambda *a: 50.0), \
                patch.object(run_beaker_lift, "photo_target", lambda run: ([0] * 3, [0] * 3)):
            run_beaker_lift.execute_pour(Arm(), plan, None, args, {"steps": []}, lambda: None, [0] * 6, Path("."))
        return [on for _label, on in legs]

    def test_grasp_hop_and_tilts_stay_slow_both_ways(self):
        out = [True,                                                   # away from the bottle
               True, True, False, False, True, True, True,             # stage pre grasp hop lift rise over
               False, False, False, False, False]                      # tilt down flow pour_mid pour
        back = [False, False, False, False, False,                     # back to pour_mid flow down tilt over
                True, True, True,                                      # rise, lift, 20 mm above the pan
                False, False, False,                                   # onto the pan, open the jaws, out sideways
                True, True]                                            # stage, photo pose
        self.assertEqual(self.run_pour(16), out + back)

    def test_a_slow_rehearsal_stays_slow(self):
        self.assertEqual(set(self.run_pour(8)), {False})


if __name__ == "__main__":
    unittest.main()
