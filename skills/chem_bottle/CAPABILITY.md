---
description: 化学台① 瓶子交接倒液：左臂从台面夹起试剂瓶交给右臂，右臂贴近左天平烧杯杯口倒液，再交回左臂放回原处。可只做规划预检；真机运动前等待操作员确认。
---

# ① 瓶子交接倒液（chem_bottle）

左臂从台面夹起试剂瓶交给右臂，右臂贴近左天平烧杯杯口倒液，再交回左臂放回原处。

- 前提：两臂在拍照位、空闲下使能；没有 STOP 文件；没有别的实验在运行（先调用 `robonix/skill/chem_demo/bench` 查看）。
- 输入：`live`。false = 只用真实控制器和相机做规划预检，不运动；true = 真机执行。
- 真机执行前会进入 PENDING，等待操作员在工作站运行 `python -m chem_skill.confirm <run_id>` 确认；超时未确认则取消，不会运动。
- 结束：两臂回拍照位并下使能，所以几个分段技能可以按需要任意顺序调用。
- 取消：先写 STOP 文件让这一段自己停下，超时再对两臂发 StopScript；STOP 文件需操作员检查现场后删除。
- 依赖：left_arm、right_arm、left_gripper、right_gripper、top_camera、left_wrist_camera、right_wrist_camera、front_camera 原语。
