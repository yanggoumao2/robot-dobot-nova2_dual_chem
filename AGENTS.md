# Working on this repository

Robonix deployment of the dual Dobot Nova2 chemistry bench. README.md explains the bench, the four
stages and the deployments; read it first.

## Where things run

- The robot, cameras, jaws and Robonix (`rbnx`, Atlas, Pilot) are on the HP workstation
  (`ssh hp-workstation`), checkout `/home/yxy/data/projects/robot-dobot-nova2_dual_chem`.
  `source /home/yxy/data/tools/robonix-env.sh` gives `rbnx`, `uv` and `NOVA2_PYTHON` (the venv to use).
- The workstation has no internet. Code reaches it as a git bundle copied over ssh, then a
  fast-forward there; GitHub is pushed from the Windows/Cage side.
- `calibration-data/` and `.venv-perception/` are machine-local and git-ignored. On the workstation
  they link to `/home/yxy/data/projects/dobot-chem-demo/`, the bench's original project, so both
  projects share one calibration and one STOP file.
- `local/` (git-ignored) holds machine-specific helper scripts and notes, if present.

## Rules for the real robot

- Never start a live (moving) run without the operator's explicit go-ahead for that run.
  Preflight (`live=false`) and read-only checks are fine.
- With Pilot, a live run waits in PENDING until the operator runs `bash confirm.sh <run_id>` on the
  workstation. Do not confirm on the operator's behalf unless they said so for that run.
- A run that failed is reported, not retried automatically. Never delete
  `calibration-data/chem-demo/STOP` without the operator's say-so.
- The Pilot model key lives only in `/home/yxy/data/tools/vlm.env` (mode 600). Never print it or
  commit it.

## Code

- `chem_demo/` and its support packages were split out of
  https://github.com/yanggoumao2/dobot-atomic-skills (branch history kept). That repository's
  `feature/chem-demo` branch continues the non-Robonix demo; changes do not flow between the two
  automatically.
- Repository root = deployment root: package paths in the manifests are `./primitives/...` and
  `./skills/...`; Python code finds the root with `Path(__file__).resolve().parents[n]`.
- Tests: `python -m pytest -q` (unit and deployment checks), and on the workstation
  `"$NOVA2_PYTHON" tests/bench_wire_fake.py --capabilities "$(rbnx path capabilities)"`
  (every primitive and skill against fake devices; touches no hardware).
- Shell scripts stay LF and executable (100755): Robonix catalog checks both.
- The repository is meant for the Robonix package catalog (`syswonder/robonix-package-catalog`,
  `catalog.yaml` → `robots:`), which reads `robonix_manifest.yaml` on the default branch. Keep its
  `catalog:` block valid (maintainers as `Name <email>`).
