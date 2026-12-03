"""Read-only bench summary (what a planner checks before choosing a stage). Reads only shared state, so
it sees runs of every chem_demo provider: the bench lock, the pending confirmation, the newest run log,
the STOP file, and both arms through their primitives' passive 30004 read (nothing is commanded)."""

from __future__ import annotations

import fcntl
import os
from typing import Any, Callable


def _lock_holder(path) -> str | None:
    """Text of the holder if the bench lock is held by a run, else None."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return os.read(fd, 1000).decode("utf-8", "replace").strip().replace("\t", " ") or "?"
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)


def _last_run(log_dir) -> str | None:
    logs = sorted(log_dir.glob("chem-*.log"), key=lambda p: p.stat().st_mtime)
    if not logs:
        return None
    lines = [l.strip() for l in logs[-1].read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
    return f"{logs[-1].stem}：{lines[-1][-200:] if lines else '（无输出）'}"


def bench_state(runner, verbose: bool = False, arm_state: Callable[[str], dict[str, Any]] | None = None,
                near_photo: Callable[[str, Any], bool] | None = None) -> tuple[bool, str]:
    """(ready, summary). ready = both arms idle (mode 4, disabled) at the photo pose, no STOP file, no run
    holding the bench."""
    if arm_state is None:
        from chem_demo.robonix_hw import arm_state as remote_state
        arm_state = lambda side: remote_state(side, passive=True)       # noqa: E731
    if near_photo is None:
        from chem_demo.stations import near_photo
    lines, ready = [], True
    for side, name in (("left", "左臂"), ("right", "右臂")):
        try:
            st = arm_state(side)
        except Exception as error:  # noqa: BLE001 - report, do not raise: this is a status tool
            lines.append(f"{name}：读不到状态（{type(error).__name__}: {error}）")
            ready = False
            continue
        at_photo = near_photo(side, st["pose"])
        idle = int(st["mode"]) == 4 and not st.get("enabled")
        ready &= at_photo and idle
        text = f"{name}：{'在拍照位' if at_photo else '不在拍照位'}，mode {st['mode']}（{'空闲、已下使能' if idle else '非空闲'}）"
        if verbose:
            text += f"，位姿 {[round(float(v), 1) for v in st['pose']]}"
        lines.append(text)
    runner.log_dir.mkdir(parents=True, exist_ok=True)
    if runner.stop_file.exists():
        ready = False
        lines.append("有急停 STOP 文件：需操作员检查现场后删除，删除前不能运行")
    else:
        lines.append("没有 STOP 文件")
    holder = _lock_holder(runner.bench_lock)
    if holder:
        ready = False
        lines.append(f"正在运行：{holder}")
        if runner.pending_file.exists():
            lines.append("（这次真机运行正在等待操作员确认）")
    else:
        last = _last_run(runner.log_dir)
        lines.append(f"没有正在运行的实验；上一次 {last}" if last else "没有正在运行的实验")
    lines.append("可以开始" if ready else "现在不能开始")
    return ready, "\n".join(lines)
