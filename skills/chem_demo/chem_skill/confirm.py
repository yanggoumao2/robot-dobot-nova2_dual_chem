"""Operator confirmation of a pending live chem_demo run (Kunyu 12-04: every live run a model asks for
is confirmed by a person first). Not a Robonix capability on purpose: no model can call it.

    python -m chem_skill.confirm            # show the pending run and ask y/N
    python -m chem_skill.confirm <run_id>   # confirm that run (must be the pending one)
    python -m chem_skill.confirm --no       # refuse: the run is not started (it times out)

Run from the repo root (or with --repo).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run_id", nargs="?", default="")
    p.add_argument("--no", action="store_true", help="不确认（等它超时取消）")
    p.add_argument("--repo", type=Path, default=REPO_ROOT)
    args = p.parse_args(argv)
    runs = args.repo / "calibration-data" / "chem-demo" / "robonix-runs"
    try:
        lines = (runs / "PENDING").read_text(encoding="utf-8").splitlines()
    except OSError:
        print("没有等待确认的真机运行")
        return 1
    pending, what, since = (lines + ["", "", ""])[:3]
    print(f"等待确认：{pending}\n  内容：{what}\n  提出时间：{since}")
    if args.no:
        print("不确认：这次运行不会开始（超时后自动取消）")
        return 0
    if args.run_id and args.run_id != pending:
        print(f"拒绝：{args.run_id} 不是正在等待确认的运行")
        return 2
    if not args.run_id:
        answer = input("确认现场安全（台面就位、人在急停旁），让机械臂运动？输入 yes 确认：").strip()
        if answer != "yes":
            print("未确认")
            return 1
    (runs / "CONFIRM").write_text(pending + "\n", encoding="utf-8")
    print("已确认，机械臂即将开始运动")
    return 0


if __name__ == "__main__":
    sys.exit(main())
