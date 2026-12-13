# C73 CLI wiring notes
CHANGELOG: `odyssean ui [--host H] [--port P] [--i-understand-no-auth]` starts the local web UI (behind `features.cv_matching` and the `ui` extra). It binds 127.0.0.1:8765 by default and refuses any other host without `--i-understand-no-auth` (exit 1).
Deviations: a single command, not a `ui serve` group (the plan names no subcommand). `create_app` and `serve` gain an optional `app_settings` so the pages read the user's real settings; `cv_limits` defaults to `app_settings.cv`.
Learnings: none.
Follow-ups: pages arrive with C76 to C78.
