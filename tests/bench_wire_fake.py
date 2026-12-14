"""The workstation deployment end to end with fake devices: no arm, jaw or camera is touched.

Starts a private Atlas, the eight primitives of robonix_manifest.yaml (real driver code,
device classes from nova2_fakes) and the chem_demo skill, runs their lifecycle, then:
  * bench_client_check.py with CHEM_HW_BACKEND=robonix: the chem demo's own hardware entry points
    reach the fakes through Atlas/gRPC, and direct device access is refused;
  * the skill over MCP: live runs refused while allow_live is false, bad stages and unknown runs rejected.

    python tests/bench_wire_fake.py --capabilities "$(rbnx path capabilities)"
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

import grpc
import yaml
from robonix_api import ATLAS, codegen

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT
TESTS = Path(__file__).resolve().parent
DRIVER = "robonix/lifecycle/driver"
# Made-up calibration for the stages' camera geometry; the bench's own calibration is machine-local.
SYNTHETIC_CALIBRATION = TESTS / "fixtures" / "synthetic_calibration"
MODULES = {"nova2_arm": "nova2_arm.driver", "nova2_gripper": "nova2_gripper.driver",
           "nova2_camera": "nova2_camera.driver", "chem_demo": "chem_skill.main",
           **{f"chem_{s}": "chem_skill.stage_main" for s in ("bottle", "beaker", "titrate", "stir")}}


def check(ok, what):
    if not ok:
        raise RuntimeError(f"FAIL: {what}")
    print(f"ok  {what}", flush=True)


def call(provider, contract, request, transport="grpc"):
    with ATLAS.connect_channel(consumer_id="bench_test", provider_id=provider, contract_id=contract,
                               transport=transport) as channel:
        return channel.call(request, timeout=20)


def pythonpath(package: Path) -> str:
    api = subprocess.run(["rbnx", "path", "robonix-api"], capture_output=True, text=True, check=True).stdout.strip()
    generated = package / "rbnx-build" / "codegen"
    shared = ROOT / "skills" / "chem_demo"          # the stage packages run chem_skill from here
    return os.pathsep.join(map(str, (api, package, shared, ROOT, generated / "proto_gen",
                                     generated / "robonix_mcp_types", REPO, TESTS, os.environ.get("PYTHONPATH", ""))))


def run(atlas_bin: str, capabilities: Path) -> None:
    # This process talks to Atlas and calls the skill over MCP itself: put the generated stubs and MCP
    # types (`rbnx build`) on sys.path, as the packages' start scripts do for theirs.
    for package in (ROOT / "primitives" / "nova2_arm", ROOT / "skills" / "chem_demo"):
        if codegen.ensure_proto_gen(package) is None:
            raise SystemExit(f"缺少 {package.relative_to(ROOT)}/rbnx-build/codegen（atlas_pb2 等生成文件）："
                             "先在仓库根目录运行 rbnx build -f robonix_manifest.yaml")
    manifest = yaml.safe_load((ROOT / "robonix_manifest.yaml").read_text(encoding="utf-8"))
    entries = [(e, "primitive") for e in manifest["primitive"]] + [(e, "skill") for e in manifest["skill"]]
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        endpoint = f"127.0.0.1:{reservation.getsockname()[1]}"
    os.environ.update(ROBONIX_ATLAS=endpoint, ROBONIX_PROVIDER_BIND_HOST="127.0.0.1",
                      ROBONIX_ADVERTISE_HOST="127.0.0.1", NO_PROXY="localhost,127.0.0.1", no_proxy="localhost,127.0.0.1")
    os.environ.pop("CHEM_HW_BACKEND", None)
    with tempfile.TemporaryDirectory() as logs, ExitStack() as stack:
        fake_log = Path(logs) / "devices.jsonl"

        def start(command, name, cwd, env):
            output = stack.enter_context(open(Path(logs) / f"{name}.log", "w+", encoding="utf-8"))
            process = subprocess.Popen(command, cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT)
            stack.callback(lambda: (process.terminate(), process.wait(10)))
            return process, output

        env = {**os.environ, "SCRIBE_LOG_DIR": logs, "NOVA2_FAKE_LOG": str(fake_log),
               "CHEM_CALIBRATION_SESSION": str(SYNTHETIC_CALIBRATION), "CHEM_ALLOW_SYNTHETIC_CALIBRATION": "1"}
        start([atlas_bin, "--listen", endpoint, "--capabilities", str(capabilities),
               "--capabilities", str(ROOT / "capabilities")], "atlas", logs, env)
        with grpc.insecure_channel(endpoint, options=[("grpc.enable_http_proxy", 0)]) as wire:
            grpc.channel_ready_future(wire).result(timeout=10)
        for entry, kind in entries:
            name, package = entry["name"], ROOT / entry["path"]
            child_env = {**env, "RBNX_INSTANCE_NAME": name, "ROBONIX_DRIVER_CONTRACT_ID": DRIVER,
                         "RBNX_PACKAGE_ROOT": str(package), "PYTHONPATH": pythonpath(package)}
            if package.name.startswith("chem_") and package.name != "chem_demo":
                child_env["CHEM_STAGE"] = package.name[len("chem_"):]
            module = MODULES[package.name]
            command = ([sys.executable, str(TESTS / "fake_launch.py"), module] if kind == "primitive"
                       else [sys.executable, "-m", module])
            child, output = start(command, name, package, child_env)
            declared = yaml.safe_load((package / "package_manifest.yaml").read_text(encoding="utf-8"))
            expected = {c["name"] for c in declared["capabilities"]} | {DRIVER}
            deadline = time.monotonic() + 60
            while True:
                found = ATLAS.find_capability(provider_id=name)
                if {c.contract_id for c in found} == expected:
                    break
                if child.poll() is not None or time.monotonic() > deadline:
                    output.seek(0)
                    raise RuntimeError(f"{name} registration failed\n{output.read()}")
                time.sleep(0.2)
            for command_id in (0, 1):     # INIT, ACTIVATE (the skill too: Executor would activate it)
                reply = call(name, DRIVER, {"command": command_id, "config_json": json.dumps(entry.get("config", {}))})
                check(reply.ok, f"{name} lifecycle {command_id}: {getattr(reply, 'error', '')}")

        client = subprocess.run([sys.executable, str(TESTS / "bench_client_check.py")], cwd=str(REPO),
                                env={**env, "CHEM_HW_BACKEND": "robonix",
                                     "PYTHONPATH": pythonpath(ROOT / "skills" / "chem_demo")},
                                capture_output=True, text=True, timeout=300)
        print(client.stdout, client.stderr, flush=True)
        check(client.returncode == 0, "stage-side client checks")
        moves = [json.loads(line) for line in fake_log.read_text(encoding="utf-8").splitlines()]
        check(any(m["kind"] == "move" and m["provider"] == "right_arm" and m["command"].startswith("MovL(-300.123456,")
                  for m in moves), "the MovL frame reached right_arm's controller object unchanged")

        def skill_call(contract, request):
            return call("chem_demo", "robonix/skill/chem_demo/" + contract, request, "mcp")

        def refused(contract, request, reason, why):
            try:
                skill_call(contract, request)
            except Exception as error:  # noqa: BLE001 - the skill's own refusal is the expected outcome
                check(reason in str(error), f"{why}: {str(error)[-160:]}")
                return
            check(False, why)

        # The Pilot deployment: live allowed, but only after the operator confirms (nothing starts before).
        ready = call("chem_demo", "robonix/skill/chem_demo/bench", {"verbose": True}, "mcp")
        check("左臂" in ready.summary and "右臂" in ready.summary, f"bench state: {ready.summary.splitlines()[:2]}")
        with ATLAS.connect_channel(consumer_id="bench_test", provider_id="chem_titrate",
                                   contract_id="robonix/skill/chem_demo/titrate", transport="mcp") as channel:
            started = channel.call({"live": True}, timeout=20)
            state = channel.status()
            check(state.state == "PENDING" and "chem_skill.confirm" in state.detail,
                  f"live titrate waits for the operator: {state.state}")
            busy = call("chem_demo", "robonix/skill/chem_demo/bench", {"verbose": False}, "mcp")
            check(not busy.ready and "滴定" in busy.summary, "bench shows the pending titrate run")
            try:
                call("chem_stir", "robonix/skill/chem_demo/stir", {"live": False}, "mcp")
                check(False, "a second provider must not start while titrate holds the bench")
            except Exception as error:  # noqa: BLE001 - the expected refusal
                check("占用" in str(error), "a second provider is refused while the bench is held")
            reply = channel.cancel()
            check(reply.accepted and "nothing moved" in reply.detail, f"cancel while pending: {reply.detail}")
            for _ in range(20):
                state = channel.status()
                if state.state == "CANCELED":
                    break
                time.sleep(0.3)
            check(state.state == "CANCELED", f"pending titrate canceled ({started.run_id})")
        stop_file = REPO / "calibration-data" / "chem-demo" / "STOP"
        check(not stop_file.exists() or "canceled by Robonix skill run" not in stop_file.read_text(encoding="utf-8"),
              "canceling a pending run writes no STOP file")
        refused("run", {"from_stage": "stir", "to_stage": "bottle", "live": False}, "comes after", "reversed stages")
        refused("run", {"from_stage": "mix", "to_stage": "", "live": False}, "unknown stage", "unknown stage")
        refused("run/status", {"run_id": "chem-nope"}, "unknown chem_demo run", "unknown run id")
        # The bench driver script: finds the skill ACTIVE, starts a plan-only run and follows it to the
        # end (against fake cameras the flow itself may fail; the client path is what is checked).
        driven = subprocess.run([sys.executable, str(TESTS / "bench_run_skill.py"), "--preflight", "--to", "bottle"],
                                cwd=str(REPO), env={**env, "PYTHONPATH": pythonpath(ROOT / "skills" / "chem_demo")},
                                capture_output=True, text=True, timeout=600)
        print(driven.stdout[-3000:], driven.stderr[-2000:], flush=True)
        stop_file = REPO / "calibration-data" / "chem-demo" / "STOP"
        stray = stop_file.exists() and "canceled by Robonix skill run" in stop_file.read_text(encoding="utf-8")
        if stray:
            stop_file.unlink()     # written by this test's own skill; a real operator STOP never matches
        check(not stray, "the followed run was not canceled behind the client's back (no STOP file)")
        check("already active" in driven.stdout and "started chem-" in driven.stdout
              and any(s in driven.stdout for s in (" SUCCEEDED: ", " FAILED: ")), "bench_run_skill.py drives a run")
        print("BENCH WIRE (FAKE DEVICES) PASSED", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--atlas-bin", default="robonix-atlas")
    parser.add_argument("--capabilities", type=Path, required=True)
    args = parser.parse_args()
    run(args.atlas_bin, args.capabilities.resolve())
