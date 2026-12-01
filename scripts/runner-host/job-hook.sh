#!/usr/bin/env bash
# Runs before and after every job (ACTIONS_RUNNER_HOOK_JOB_STARTED and _COMPLETED in the runner's .env).
# Nothing from one job's database or shared-memory files reaches the next job. The runner only accepts
# hook files whose names end in .sh, .ps1 or .js.
"$(dirname "$0")/pg-throwaway" stop || true
# install.sh gives each runner its own /dev/shm. The sweep still takes only this runner's files, whose
# names carry its CI_PG_PORT, in case the hook runs where /dev/shm is shared. Sweeping every file the user
# owns there deletes the database of a job running on another runner.
if [ -n "${CI_PG_PORT:-}" ]; then
  find /dev/shm -mindepth 1 -maxdepth 1 -user "$(id -un)" -name "*${CI_PG_PORT}*" -exec rm -rf {} + 2>/dev/null || true
fi
