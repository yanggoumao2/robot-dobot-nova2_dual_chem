# Dobot Nova2 双臂化学台 · Robonix 整机部署

![双臂化学台：右臂持瓶向烧杯倒液](assets/robot.jpg)

两台越疆 Nova2 机械臂配飞特舵机夹爪，在化学台上完成一套配液演示，共四段：

1. **瓶子交接倒液**：左臂抓起试剂瓶交给右臂，右臂把液体倒进烧杯，再放回瓶子；
2. **烧杯倒液**：抓起烧杯，把液体倒进另一个烧杯；
3. **滴定**：右臂拿胶头滴管吸液，在烧杯上方逐滴滴入，再放回；
4. **玻璃棒搅拌**：拿玻璃棒在烧杯里搅拌。

四段既能一次跑完，也能单独调用。每段都是 Robonix 技能，结束时机械臂回到拍照位。接上 Pilot 后可以直接说一句话，比如“预检一下滴定，不要动”“在真机上做一次滴定”。凡是要让真机动的请求，都要先由台前的操作员确认，模型不能替人确认。

部署对照 Robonix 源码 `fb76dc9c2766f71936c7f20b39f09994965e1176`。[官方接入指南](https://book.robonix.ai/integration-guide/vendor-onboarding) · [软件包与部署清单规范](https://book.robonix.ai/integration-guide/packaging-spec)

## 仓库内容

| 路径 | 内容 |
| --- | --- |
| `robonix_manifest.yaml` | 真机整机部署：8 个原语 + 5 个技能 + Pilot，所有真机运行需操作员确认 |
| `robonix_manifest.check.yaml` | 只读变体：同样的设备和技能，不允许任何运动，不带 Pilot |
| `robonix_manifest.live.yaml` | 无模型变体：允许运动、不带 Pilot，由脚本直接调用技能 |
| `robonix_manifest.sim.yaml` | 离线模拟：两条内存模拟臂和两只模拟夹爪，不接硬件 |
| `soma.yaml`、`soma.sim.yaml`、`urdf/` | 整机部件描述和双臂 URDF |
| `primitives/` | 原语：`nova2_arm`（机械臂）、`nova2_gripper`（飞特夹爪）、`nova2_camera`（三台 D405 和一台 C920） |
| `skills/` | 技能：`chem_demo`（整套四段 + 台面状态查询），`chem_bottle` / `chem_beaker` / `chem_titrate` / `chem_stir`（单段） |
| `capabilities/` | 本部署自定义的能力约定（TOML + IDL），构建时复制进各包 |
| `pilot/SOUL.md` | Pilot 守则：先查台面、默认只预检、等操作员确认、一次一段、不自动重试 |
| `confirm.sh` | 操作员确认真机运行：`bash confirm.sh <run_id>` |
| `chem_demo/` | 四段动作的实现：视觉定位、倒液规划、交接、滴定、搅拌、整套流程 |
| `task_skills/`、`dobot_control/`、`vision_pick/`、`scripts/`、`third_party/` | 机械臂驱动、夹爪舵机 SDK、化学台几何与运动、杯子定位，供 `chem_demo/` 使用 |
| `tests/` | 部署检查、假设备全链路验收、四段动作的单元测试 |

`chem_demo/` 及其依赖的代码从 [dobot-atomic-skills](https://github.com/yanggoumao2/dobot-atomic-skills) 拆分而来，保留了提交历史。

## 台架准备

以下内容随台架而定，不在仓库里，放在仓库根目录（已在 `.gitignore` 中）：

- `calibration-data/`：相机标定、手眼标定、拍照位、分割模型（`chem-demo/models/`）和运行记录。运行时的急停文件 `calibration-data/chem-demo/STOP` 也在这里。
- `.venv-perception/`：视觉环境（OpenCV、pyrealsense2、PyTorch 等）。手腕视觉子进程使用它。

工作站上这两个目录是指向原化学台工程的链接，两个工程共用同一份标定和同一个急停文件。换台架时需要重新标定，不能沿用旧几何数据。

## 真机部署（HP 工作站）

两台 Nova2 控制器（192.168.5.1/.2）、两只飞特夹爪、三台 D405 和一台 C920 都接在工作站上。

| 实例 | 软件包与配置 | 说明 |
| --- | --- | --- |
| `left_arm`、`right_arm` | `nova2_arm`，`backend: dobot` | 本进程独占控制器 29999/30003/30004；`nova2/{state,dashboard,kinematics,move}` 走 chem_demo 原有的 LiveDriver 代码（重试、MovL/JointMovJ 精确回显） |
| `left_gripper`、`right_gripper` | `nova2_gripper`，`backend: feetech` | 本进程独占串口；`nova2/servo` 用演示调参时的 0–255 码；标准宽度接口按 91.6 mm 全开线性估计 |
| `top_camera`、`left_wrist_camera`、`right_wrist_camera`、`front_camera` | `nova2_camera`，`role` | D405 按 `chem_demo/camera_roles.json` 取序列号；C920 单帧与录像 |
| `chem_demo` | `skills/chem_demo` | MCP：`run`、`run/status`、`run/cancel`、`bench`（只读台面状态） |
| `chem_bottle` 等四个 | `skills/chem_<段名>` | 每段一个技能：`<段名>`、`<段名>/status`、`<段名>/cancel` |

设备接口全部走 gRPC，Pilot 只能看到技能。启动时不打开任何设备，首个请求才连接。取消会写 `calibration-data/chem-demo/STOP`，各段按原有停止逻辑自停，超时后两臂 StopScript；现场确认后删掉该文件才能再跑。

工作站命令（工具装在 `/home/yxy/data/tools`，Robonix 源码 `/home/yxy/data/robonix/robonix-fb76dc9`）：

```bash
source /home/yxy/data/tools/robonix-env.sh        # rbnx、cargo、uv、NOVA2_PYTHON
cd /home/yxy/data/projects/robot-dobot-nova2_dual_chem
rbnx build -f robonix_manifest.yaml
"$NOVA2_PYTHON" tests/bench_wire_fake.py --capabilities "$(rbnx path capabilities)"   # 假设备全链路，不碰硬件
rbnx boot -f robonix_manifest.yaml     # Pilot 需要 VLM_BASE_URL / VLM_API_KEY / VLM_MODEL
```

`NOVA2_PYTHON` 是 `/home/yxy/data/tools/nova2-venv`：以 `.venv-perception` 为底（`--system-site-packages`，不改动原环境），另装 robonix-api。

## 用一句话指挥（Pilot）

`robonix_manifest.yaml` 带 Pilot。Pilot 的守则在 `pilot/SOUL.md`。

- 模型：阿里云百炼 OpenAI 兼容接口。key、接口地址、模型名放在工作站 `/home/yxy/data/tools/vlm.env`（权限 600，
  不进仓库），变量名 `VLM_BASE_URL` / `VLM_API_KEY` / `VLM_MODEL`。qwen-plus 跟不上 Pilot 的 RTDL 计划格式（2026-12-04 实测连续
  输出错误的计划控制指令），用 qwen3.7-max。
- 联网：工作站本身不能上外网；Pilot 经 Windows 代理的反向隧道（`ssh -N -R 127.0.0.1:18766:127.0.0.1:7897 hp-workstation`）
  访问百炼，启动前设 `HTTPS_PROXY=http://127.0.0.1:18766`、`NO_PROXY=localhost,127.0.0.1`。
- 真机确认：每个技能都是 `allow_live: true` + `confirm_live: true`。Pilot 发起的真机运行先停在 PENDING，
  操作员在工作站运行 `bash confirm.sh`（显示内容，输入 yes）后才运动；600 s 内不确认则取消、不运动。
  确认不是 Robonix 能力，模型无法替人确认。
- 对话：`rbnx ask "看一下化学台状态"`、`rbnx ask "预检一下滴定，不要动"`、`rbnx chat`（交互式）。

## 测试

```bash
python -m pytest -q          # 需要 PyYAML、numpy、OpenCV、SciPy、pyserial
```

干净的仓库即可运行：没有 `calibration-data/` 时，用真实照片回放的测试自动跳过；需要相机几何的测试用
`tests/fixtures/synthetic_calibration/`。那是编造的测试标定（`synthetic_only: true`），不对应任何真实台子，
`load_camera` 默认拒绝它，只有测试显式允许（`CHEM_ALLOW_SYNTHETIC_CALIBRATION=1`）才能读取。
`tests/bench_wire_fake.py` 需先运行 `rbnx build -f robonix_manifest.yaml`（生成 Atlas 存根），并自动改用这份合成标定。

真机验证记录（2026-12-03/04）：经 Robonix 技能整套四段连续成功 3 次（638 s、646 s、652 s）；经 Pilot 完成台面查询、滴定预检和操作员确认后的真机滴定（119 s）。

## 离线模拟部署

`robonix_manifest.sim.yaml` 在同一台电脑上运行 Atlas、Soma、两条六轴 Nova2 模拟臂和两个模拟平行夹爪，不需要模型密钥、ROS 2 或机器人连接。

| 实例 | Robonix 标准能力 | 输入和反馈 |
| --- | --- | --- |
| `left_arm`、`right_arm` | `robonix/primitive/arm/{joint_command,joint_states}` | gRPC 客户端流输入、服务端流反馈。每帧使用 `sensor_msgs/JointState`，六个关节的名称带左右前缀，位置单位为 rad。 |
| `left_gripper`、`right_gripper` | `robonix/primitive/gripper/{info,open,move,grip,stop,state}` | 前五项为 MCP 调用；`state` 为 gRPC 服务端流。开口单位为 m，模拟全行程为 0.08 m。命令应答表示受理，到位由状态流确认。 |

Linux 上安装固定版本的 Robonix：

```bash
git clone https://github.com/syswonder/robonix.git
cd robonix
git checkout --detach fb76dc9c2766f71936c7f20b39f09994965e1176
git submodule update --init --recursive
uv venv --seed .venv
source .venv/bin/activate
uv pip install './pylib/robonix-api[codegen]'
make install
rbnx setup "$PWD"
```

回到本仓库根目录，构建、做进程间验收、启动：

```bash
rbnx build -f robonix_manifest.sim.yaml
python tests/wire_smoke.py --capabilities "$(rbnx path capabilities)"
rbnx boot -f robonix_manifest.sim.yaml
```

`wire_smoke.py` 启动自己的临时 Atlas 和四个模拟进程，按清单初始化与激活，移动左臂第一关节 0.05 rad、让右爪到达 0.04 m，检查另一条臂和另一只夹爪保持原值。Windows 上可用 `test-wire.ps1 -RobonixSource <源码目录> -Python <python>` 做同样的验收。

单臂连杆的关节变换取自越疆 Nova2 描述，双臂安装间距 0.60 m、夹爪外形和 80 mm 开口用于模拟。模拟只覆盖能力发现、生命周期、关节指令和夹爪反馈；接触、持物、碰撞和相机不在模拟范围内。

## 许可证

MIT，见 [LICENSE](LICENSE)。第三方代码见 [THIRD-PARTY-LICENSES](THIRD-PARTY-LICENSES) 和 `third_party/`。
