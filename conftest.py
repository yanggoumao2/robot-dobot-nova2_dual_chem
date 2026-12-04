"""Make the provider packages importable for the tests; keep machine-local folders out of collection."""

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "primitives/nova2_arm"), str(ROOT / "primitives/nova2_gripper")]
# Machine-local data and environments (calibration-data holds copies of old test files).
collect_ignore_glob = ["primitives/*/rbnx-build", "skills/*/rbnx-build", "calibration-data", ".venv*",
                       "showcase", "local", "rbnx-boot"]
