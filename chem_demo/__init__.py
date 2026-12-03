"""Dual-arm dosing and stirring demo: markerless perception and task flow (work in progress)."""

import os as _os

if _os.environ.get("CHEM_HW_BACKEND") == "robonix":
    # A stage started by the Robonix skill: the devices belong to the primitives (robonix/nova2).
    from chem_demo.robonix_hw import install_guard as _install_guard
    _install_guard()
