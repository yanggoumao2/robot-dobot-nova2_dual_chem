#!/usr/bin/env bash
# Start this provider locally; Robonix handles Atlas and transport sockets.
set -eo pipefail

PKG_ROOT="$RBNX_PACKAGE_ROOT"
if [[ -z "$PKG_ROOT" ]]; then
  PKG_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
fi
CODEGEN_ROOT="$PKG_ROOT/rbnx-build/codegen"
NOVA2_ROOT="$(cd "$PKG_ROOT/../.." && pwd)"
REPO_ROOT="$(cd "$NOVA2_ROOT/../.." && pwd)"
# This process owns the serial port: it must never route itself back through Robonix.
unset CHEM_HW_BACKEND
export PYTHONPATH="$(rbnx path robonix-api):$PKG_ROOT:$NOVA2_ROOT:$CODEGEN_ROOT/proto_gen:$REPO_ROOT:$PYTHONPATH"

cd "$PKG_ROOT"
exec "${NOVA2_PYTHON:-python3}" -m nova2_gripper.driver
