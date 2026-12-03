#!/usr/bin/env bash
set -eo pipefail

PKG_ROOT="$RBNX_PACKAGE_ROOT"
if [[ -z "$PKG_ROOT" ]]; then
  PKG_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
fi
NOVA2_ROOT="$(cd "$PKG_ROOT/../.." && pwd)"
REPO_ROOT="$(cd "$NOVA2_ROOT/../.." && pwd)"
CODEGEN_ROOT="$PKG_ROOT/rbnx-build/codegen"
export CHEM_STAGE=titrate
export PYTHONPATH="$(rbnx path robonix-api):$PKG_ROOT/../chem_demo:$CODEGEN_ROOT/proto_gen:$CODEGEN_ROOT/robonix_mcp_types:$REPO_ROOT:$PYTHONPATH"

cd "$PKG_ROOT"
exec "${NOVA2_PYTHON:-python3}" -m chem_skill.stage_main
