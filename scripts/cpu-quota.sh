#!/usr/bin/env bash
# Prints how many CPUs this process may use: the smallest cgroup v2 CPU quota on the way from its own
# cgroup up to the root, or nproc when that is smaller or no quota is set. A whole number, at least 1.
#
#   workers=$(scripts/cpu-quota.sh)            # CPUs this job may use
#   workers=$(scripts/cpu-quota.sh --minus 4)  # the same, less 4, never below 1
#
# nproc, Node's os.availableParallelism() and most test runners count the CPUs they can see, which on a
# runner in a capped slice is the whole machine. A tool that starts one worker per visible CPU then runs
# far more workers than the cap allows, and each one gets a sliver of CPU.
set -euo pipefail
minus=0
if [ "${1:-}" = --minus ]; then minus=${2:?--minus needs a number}; fi
[[ "$minus" =~ ^[0-9]+$ ]] || { echo "--minus takes a whole number" >&2; exit 1; }

cpus=$(nproc)
rel=$(awk -F: '$1 == "0" { print $3; exit }' /proc/self/cgroup 2>/dev/null || true)
d="/sys/fs/cgroup${rel}"
while [ -n "$rel" ] && [ "$d" != /sys/fs/cgroup ] && [ "$d" != / ]; do
  if read -r quota period < "$d/cpu.max" 2>/dev/null && [ "$quota" != max ] && [ "$period" -gt 0 ]; then
    q=$(( quota / period ))
    if [ "$q" -lt 1 ]; then q=1; fi
    if [ "$q" -lt "$cpus" ]; then cpus=$q; fi
  fi
  d=$(dirname "$d")
done
cpus=$(( cpus - minus ))
if [ "$cpus" -lt 1 ]; then cpus=1; fi
echo "$cpus"
