---
description: 双臂配液演示：瓶子交接倒液、烧杯倒液、滴管滴定、玻璃棒搅拌；可只做规划预检，支持状态查询与取消。
---

# 双臂配液搅拌（chem_demo）

在 Nova2 双臂化学台上按顺序执行四段：

1. bottle：左臂抓试剂瓶交给右臂，右臂倒进左天平烧杯，瓶子放回。
2. beaker：左臂端起左天平烧杯，倒进目标烧杯，放回。
3. titrate：右臂取滴管吸液，在目标烧杯中心滴 5 滴，放回。
4. stir：右臂取玻璃棒在目标烧杯里正反搅拌，放回。

- 输入：`from_stage`、`to_stage`（空 = 整套），`live`（false = 只用真实控制器与相机做规划预检，不运动）。
- 依赖：left_arm/right_arm（真机控制器）、left_gripper/right_gripper（Feetech 夹爪）、top/left_wrist/right_wrist/front 四个相机原语均为 ACTIVE。
- 真机运动（live=true）只有在部署配置 `allow_live: true` 时才接受；否则拒绝。
- 取消：先写 STOP 文件让当前段按原有停止逻辑自行停下，超时后向两臂发 StopScript 并结束进程。STOP 文件需操作员确认现场后删除，才能再次运行。
- 成功：每段自己的到位、夹持与视觉检查全部通过；任一段失败即停在原处，后续段不执行。
