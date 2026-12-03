#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -eo pipefail

PKG_ROOT="$RBNX_PACKAGE_ROOT"
if [[ -z "$PKG_ROOT" ]]; then
  PKG_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
fi

# The deployment's Nova2 contracts live once in robonix/nova2/capabilities; every package
# generates its bindings from the same copy.
rm -rf "$PKG_ROOT/capabilities"
cp -r "$PKG_ROOT/../../capabilities" "$PKG_ROOT/capabilities"

if [[ "$RBNX_BUILD_CLEAN" == "1" ]]; then
  rbnx codegen -p "$PKG_ROOT" --clean
else
  rbnx codegen -p "$PKG_ROOT"
fi
echo "[nova2_arm/build] done"
