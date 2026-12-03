"""Run one primitive's real driver module with its device class swapped for a fake (nova2_fakes)."""

import runpy
import sys

import nova2_fakes

module = sys.argv[1]
nova2_fakes.patch(module)
runpy.run_module(module, run_name="__main__", alter_sys=True)
