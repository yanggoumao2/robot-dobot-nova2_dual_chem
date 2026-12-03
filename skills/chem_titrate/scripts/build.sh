#!/usr/bin/env bash
set -eo pipefail

PKG_ROOT="$RBNX_PACKAGE_ROOT"
if [[ -z "$PKG_ROOT" ]]; then
  PKG_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
fi

# One copy of the deployment's Nova2 contracts: the skill serves chem_demo/run and is a client of
# the arm, gripper and camera contracts, so it needs all of their bindings.
rm -rf "$PKG_ROOT/capabilities"
cp -r "$PKG_ROOT/../../capabilities" "$PKG_ROOT/capabilities"

CODEGEN_FLAGS=(--mcp)
[[ "$RBNX_BUILD_CLEAN" == "1" ]] && CODEGEN_FLAGS+=(--clean)
exec rbnx codegen -p "$PKG_ROOT" "${CODEGEN_FLAGS[@]}"
