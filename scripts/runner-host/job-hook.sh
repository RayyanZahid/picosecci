#!/usr/bin/env bash
# Runs before and after every job (ACTIONS_RUNNER_HOOK_JOB_STARTED and _COMPLETED in the runner's .env).
# Nothing from one job's database or shared-memory files reaches the next job. The runner only accepts
# hook files whose names end in .sh, .ps1 or .js.
"$(dirname "$0")/pg-throwaway" stop || true
find /dev/shm -mindepth 1 -maxdepth 1 -user "$(id -un)" -exec rm -rf {} + 2>/dev/null || true
