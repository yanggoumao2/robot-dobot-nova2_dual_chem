"""Drive the chem_demo skill of a booted workstation deployment: activate, run, follow, cancel.

Without Pilot nothing calls Executor, so this does what Executor does on a skill's first MCP call
(Driver CMD_ACTIVATE on the INACTIVE skill), then calls the skill's own MCP tools:

    python tests/bench_run_skill.py --preflight [--from S] [--to S]
    python tests/bench_run_skill.py --live      [--from S] [--to S]     # moves both arms
    python tests/bench_run_skill.py --cancel                            # cancel the latest run

It prints the skill's status (state + last flow log line) whenever it changes, and exits 0 only on
SUCCEEDED. Ctrl-C / SIGTERM while following a run asks the skill to cancel it (the stages' STOP path,
then StopScript on both arms). The run channel stays open for the whole run: in Robonix, closing an
async run channel early cancels the run. --cancel (another process) calls run/cancel for the latest run.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time

from robonix_api import ATLAS

SKILL = "chem_demo"
DRIVER = "robonix/lifecycle/driver"
TOOLS = "robonix/skill/chem_demo/"


def call(contract: str, request: dict, transport: str, timeout: float = 60):
    with ATLAS.connect_channel(consumer_id="bench_run_skill", provider_id=SKILL, contract_id=contract,
                               transport=transport) as channel:
        return channel.call(request, timeout=timeout)


def activate() -> None:
    """Executor's ensure_skill_active: ACTIVE -> nothing to do; INACTIVE -> Driver CMD_ACTIVATE."""
    from robonix_api.atlas_types import LifecycleState

    providers = ATLAS.query(id=SKILL)
    if not providers:
        raise SystemExit("chem_demo is not registered: boot robonix_manifest.workstation.live.yaml first")
    state = LifecycleState(providers[0].state)
    if state == LifecycleState.ACTIVE:
        print("skill chem_demo already active", flush=True)
        return
    if state != LifecycleState.INACTIVE:
        raise SystemExit(f"skill chem_demo is {state.name}; activation needs INACTIVE")
    reply = call(DRIVER, {"command": 1, "config_json": ""}, "grpc", timeout=90)
    if not reply.ok:
        raise SystemExit(f"skill activation failed: {getattr(reply, 'error', reply)}")
    print(f"skill chem_demo activated ({getattr(reply, 'state', '')})", flush=True)


def tool(name: str, **request):
    return call(TOOLS + name, request, "mcp")


def follow(channel, run_id: str) -> int:
    """Poll through the run channel's own status companion; the channel stays open until the run ends.

    Robonix semantics: closing an async run channel before its run is terminal cancels the run
    (robonix_api _Execution._close calls the /cancel companion). So the channel is closed only after a
    terminal status, and a signal cancels through the same channel.
    """
    canceled = []

    def on_signal(signum, _frame):
        if not canceled:
            canceled.append(signum)
            print(f"signal {signum}: cancel {run_id}", flush=True)
            reply = channel.cancel()
            print(f"cancel -> accepted={reply.accepted} {reply.detail}", flush=True)

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    last = None
    while True:
        try:
            reply = channel.status()
        except Exception as error:  # noqa: BLE001 - one failed poll is not the run failing
            print(f"{time.strftime('%T')} status poll failed: {error}", flush=True)
            time.sleep(3)
            continue
        if (reply.state, reply.detail) != last:
            print(f"{time.strftime('%T')} {reply.state}: {reply.detail}", flush=True)
            last = (reply.state, reply.detail)
        if reply.state in ("SUCCEEDED", "FAILED", "CANCELED", "TIMEOUT"):
            return 0 if reply.state == "SUCCEEDED" else 1
        time.sleep(2)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--cancel", action="store_true")
    parser.add_argument("--from", dest="from_stage", default="")
    parser.add_argument("--to", dest="to_stage", default="")
    args = parser.parse_args()
    if args.cancel:
        reply = tool("run/cancel", run_id="")
        print(json.dumps({"accepted": reply.accepted, "detail": reply.detail}, ensure_ascii=False))
        return 0 if reply.accepted else 1
    activate()
    with ATLAS.connect_channel(consumer_id="bench_run_skill", provider_id=SKILL, contract_id=TOOLS + "run",
                               transport="mcp") as channel:
        reply = channel.call({"from_stage": args.from_stage, "to_stage": args.to_stage, "live": bool(args.live)},
                             timeout=60)
        print(f"{time.strftime('%T')} started {reply.run_id}: {reply.detail}", flush=True)
        return follow(channel, reply.run_id)


if __name__ == "__main__":
    sys.exit(main())
