# Runtime configuration for one Nova2 jaw.
#
# Supply the same package as two provider instances:
#   left_gripper  with side: left
#   right_gripper with side: right

config:
  # string; must be left or right.
  side: left

  # string, default: sim. "sim": synthetic 0.08 m stroke, no contact model.
  # "feetech": the serial jaw named by profile.arms.<side> (gripper_port, gripper_id, servo_pos).
  # The port opens on the first request, not at boot.
  backend: sim

  # string, optional: chemistry profile JSON. Default: task_skills/chemistry/profile.json.
  profile: ""

  # number, mm, default 91.6: jaw opening at code 255 (linear estimate used by the chem demo).
  jaw_open_mm: 91.6
