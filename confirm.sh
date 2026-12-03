#!/usr/bin/env bash
# Operator confirmation of the pending live chem_demo run (shows it, asks for "yes").
#   bash robonix/nova2/confirm.sh            # interactive
#   bash robonix/nova2/confirm.sh <run_id>   # confirm that run
#   bash robonix/nova2/confirm.sh --no       # do not confirm (it times out, nothing moves)
set -eo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
PYTHONPATH="$HERE/skills/chem_demo" exec python3 -m chem_skill.confirm --repo "$REPO" "$@"
