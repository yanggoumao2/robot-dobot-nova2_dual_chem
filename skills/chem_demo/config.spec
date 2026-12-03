# Runtime configuration for the chem_demo skill.

config:
  # bool, default false. true lets run(live=true) move the robots. Keep false for planning-only boots.
  allow_live: false

  # string, optional: Python with the perception stack and robonix-api; default: the interpreter
  # running this skill.
  python: ""

  # bool, default true: record the C920 during a live run (run_full_flow default).
  record: true

  # number, s, default 60: after cancel, how long the stage may take to stop itself on the STOP file
  # before the skill sends StopScript to both arms and ends the process.
  cancel_grace_s: 60

  # bool, default false. true: a live run first waits (state PENDING) until the operator confirms it at
  # the workstation with `python -m chem_skill.confirm <run_id>`; no Robonix capability can confirm, so a
  # model (Pilot) cannot approve its own request. Planning-only runs (live=false) never wait.
  confirm_live: false

  # number, s, default 600: how long a live run waits for the operator before it is canceled (nothing moves).
  confirm_timeout_s: 600
