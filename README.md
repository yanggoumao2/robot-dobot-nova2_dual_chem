# Dobot Nova2 双臂 · Robonix 离线部署

本部署在同一台电脑上运行 Atlas、Soma、两条六轴 Nova2 模拟臂和两个模拟平行夹爪。四个实例各自持有内存状态，关节和夹爪命令只作用于对应实例。整个部署只用本地软件包和回环地址，无需 Hub 账号、模型密钥、ROS 2 或机器人连接。

| 实例 | Robonix 标准能力 | 输入和反馈 |
| --- | --- | --- |
| `left_arm`、`right_arm` | `robonix/primitive/arm/{joint_command,joint_states}` | gRPC 客户端流输入、服务端流反馈。每帧使用 `sensor_msgs/JointState`，六个关节的名称带左右前缀，位置单位为 rad。 |
| `left_gripper`、`right_gripper` | `robonix/primitive/gripper/{info,open,move,grip,stop,state}` | 前五项为 MCP 调用；`state` 为 gRPC 服务端流。开口单位为 m，模拟全行程为 0.08 m。命令应答表示受理，到位由状态流确认。 |

部署固定对照 Robonix 源码 `fb76dc9c2766f71936c7f20b39f09994965e1176`。线上手册的示例修订较早，独立夹爪接口以该源码中的 IDL 为准。[官方接入指南](https://book.robonix.ai/integration-guide/vendor-onboarding) · [标准原语契约](https://github.com/syswonder/robonix/tree/fb76dc9c2766f71936c7f20b39f09994965e1176/capabilities/primitive)

## 本地快速检查

从本仓库根目录运行。Windows 和 Linux 都可使用 Python 3.10+，测试需要 PyYAML 和 pytest。

```bash
python -m pytest -q robonix/nova2
```

## 在 Windows 上运行协议验收

需要 Git、Rust 的 MSVC 工具链、Visual Studio C++ 构建工具、CMake 和 uv。以下命令从本仓库根目录的 PowerShell 运行，使用临时目录存放上游源码和 Python 环境。首次构建需要下载依赖。脚本会编译官方 Atlas、生成协议绑定并通过回环地址调用四个模拟实例。

```powershell
$src = Join-Path $env:TEMP 'robonix-fb76dc9'
git clone https://github.com/syswonder/robonix.git $src
git -C $src checkout --detach fb76dc9c2766f71936c7f20b39f09994965e1176
git -C $src submodule update --init capabilities/lib/common_interfaces capabilities/lib/rcl_interfaces capabilities/lib/unique_identifier_msgs
uv venv --python 3.10 "$src/.venv"
$python = "$src/.venv/Scripts/python.exe"
uv pip install --python $python "${src}/pylib/robonix-api[codegen]"
& ./robonix/nova2/test-wire.ps1 -RobonixSource $src -Python $python
```

## 在 Linux 上构建和启动

在有 Git、Rust、C/C++ 构建工具、Python 3.10+ 和 uv 的 Linux 主机上安装固定版本。下列命令在独立 Python 环境中安装该版本的 SDK 和代码生成依赖。后续终端也应激活同一环境。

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

进入 **本仓库** 的 `robonix/nova2` 目录。先构建，再做进程间验收，最后启动部署。

```bash
rbnx build -f robonix_manifest.yaml
python tests/wire_smoke.py --capabilities "$(rbnx path capabilities)"
rbnx boot -f robonix_manifest.yaml
```

`wire_smoke.py` 启动自己的临时 Atlas 和四个模拟进程。它按清单执行初始化与激活，移动左臂第一关节 0.05 rad、让右爪到达 0.04 m，检查另外一条臂和另一只夹爪保持原值，最后停用实例并退出。成功时打印实际关节角和开口。该验收可独立于常驻的部署运行。

部署运行后，在另一终端执行 `rbnx caps -v`，应能看到四个实例各自的能力及共享的 `robonix/lifecycle/driver`。在启动终端按 Ctrl+C 结束。四个实例的配置在 [部署清单](robonix_manifest.yaml)，整机部件与能力归属在 [Soma 描述](soma.yaml)。

## 模型和适用范围

单臂连杆的关节变换取自越疆 Nova2 描述，初始关节角沿用本项目的左右臂归位配置。双臂安装间距 0.60 m、夹爪外形和 80 mm 开口用于模拟。URDF 中固定张开的夹爪只用于展示，模拟运动后的开口以 `gripper/state` 为准。模型来源和关节限位记在 [URDF](urdf/nova2_dual.urdf)。

本阶段覆盖能力发现、生命周期、关节指令和夹爪指令的反馈。机械臂按目标直接更新关节位置，夹爪模拟空载开合。接触、持物、碰撞、笛卡尔轨迹和相机均在本次验证范围之外。该版本的 Soma 运行状态监视器读取 ROS 2 关节反馈，本部署的实时关节值从 Atlas 发现的 gRPC 状态流读取。

## 工作站真机部署（化学台 chem_demo）

`robonix_manifest.workstation.yaml` 是 HP 工作站上的真机部署：两台 Nova2 控制器、两只 Feetech 夹爪、三台 D405 和 C920 都接在工作站上。与模拟部署的区别：

| 实例 | 软件包与配置 | 说明 |
| --- | --- | --- |
| `left_arm`、`right_arm` | `nova2_arm`，`backend: dobot` | 本进程独占控制器 29999/30003/30004；`nova2/{state,dashboard,kinematics,move}` 走 chem-demo 原有 LiveDriver 代码（重试、MovL/JointMovJ 精确回显） |
| `left_gripper`、`right_gripper` | `nova2_gripper`，`backend: feetech` | 本进程独占串口；`nova2/servo` 用演示调参时的 0–255 码；标准宽度接口按 91.6 mm 全开线性估计 |
| `top_camera`、`left_wrist_camera`、`right_wrist_camera`、`front_camera` | `nova2_camera`，`role` | D405 按 `chem_demo/camera_roles.json` 取序列号；C920 单帧与录像 |
| `chem_demo` | `skills/chem_demo` | MCP：`run`、`run/status`、`run/cancel`，以 `CHEM_HW_BACKEND=robonix` 启动 `chem_demo.run_full_flow` |

设备相关接口全部是 gRPC，Pilot 只能看到 `chem_demo` 技能。启动时不打开任何设备，首个请求才连接。`allow_live` 默认 `false`：只能 `live=false` 规划预检；真机运动须在操作员守在急停旁时把它改为 `true` 再启动。取消会写 `calibration-data/chem-demo/STOP`，各段按原有停止逻辑自停，超时后两臂 StopScript；现场确认后删掉该文件才能再跑。

工作站命令（工具装在 `/home/yxy/data/tools`，Robonix 源码 `/home/yxy/data/robonix/robonix-fb76dc9`）：

```bash
source /home/yxy/data/tools/robonix-env.sh        # rbnx、cargo、uv、NOVA2_PYTHON
cd /home/yxy/data/projects/dobot-chem-demo/robonix/nova2
rbnx build -f robonix_manifest.workstation.yaml
python tests/bench_wire_fake.py --capabilities "$(rbnx path capabilities)"   # 假设备全链路，不碰硬件
rbnx boot -f robonix_manifest.workstation.yaml     # Pilot 需要 .env 中的 VLM_BASE_URL / VLM_API_KEY / VLM_MODEL
```

`NOVA2_PYTHON` 是 `/home/yxy/data/tools/nova2-venv`：以 `.venv-perception` 为底（`--system-site-packages`，不改动原环境），另装 robonix-api。

## 用一句话指挥（Pilot）

完整部署 `robonix_manifest.workstation.yaml`：8 个原语 + 5 个技能（整套 `chem_demo`，分段 `chem_bottle` / `chem_beaker` /
`chem_titrate` / `chem_stir`）+ Pilot。`chem_demo/bench` 只读查看台面。Pilot 的守则在 `pilot/SOUL.md`。

- 模型：阿里云百炼 OpenAI 兼容接口。key、接口地址、模型名放在工作站 `/home/yxy/data/tools/vlm.env`（权限 600，
  不进仓库），变量名 `VLM_BASE_URL` / `VLM_API_KEY` / `VLM_MODEL`。qwen-plus 跟不上 Pilot 的 RTDL 计划格式（12-04 实测连续
  输出错误的计划控制指令），用 qwen3.7-max。
- 联网：工作站本身不能上外网；Pilot 经 Windows 代理的反向隧道（`ssh -N -R 127.0.0.1:18766:127.0.0.1:7897 hp-workstation`）
  访问百炼，启动前设 `HTTPS_PROXY=http://127.0.0.1:18766`、`NO_PROXY=localhost,127.0.0.1`。
- 真机确认：完整部署里每个技能 `allow_live: true` + `confirm_live: true`。Pilot 发起的真机运行先停在 PENDING，
  操作员在工作站运行 `bash robonix/nova2/confirm.sh`（显示内容，输入 yes）后才运动；600 s 内不确认则取消、不运动。
  确认不是 Robonix 能力，模型无法替人确认。
- 对话：`rbnx ask "看一下化学台状态"`、`rbnx ask "预检一下滴定，不要动"`、`rbnx chat`（交互式）。
