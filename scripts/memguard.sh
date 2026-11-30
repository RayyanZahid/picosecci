#!/usr/bin/env bash
# memguard.sh <label> <command...>
#
# Runs one command, records its peak memory, and stops that command (and only that command) if it
# passes a limit. When the command ends it prints one summary line and, inside GitHub Actions, adds
# a row to the step summary. The exit code is the command's, or 137 when the guard stopped it.
#
# Memory is anonymous memory plus shared memory (shmem), in MiB. Two ways to measure it:
#
#   cgroup   The command runs in its own transient systemd scope (systemd-run --user --scope), and
#            the guard reads anon plus shmem from that cgroup's memory.stat. This counts everything
#            the command starts, even processes that leave its session, and files it writes to
#            tmpfs such as /dev/shm.
#   session  The command runs in its own session (setsid), and the guard adds up RssAnon plus
#            RssShmem for every process in that session. Shared pages are counted once per process,
#            so this can read a little high, and a file written to tmpfs counts only while a
#            process has it mapped. This works on any Linux machine.
#
# Settings, all optional:
#   MEMGUARD_LIMIT_MB   limit in MiB (default 2048)
#   MEMGUARD_INTERVAL   seconds between samples (default 0.5)
#   MEMGUARD_GRACE      seconds between TERM and KILL when stopping (default 5)
#   MEMGUARD_METHOD     auto, cgroup or session (default auto: cgroup when it works, else session)
#
# Linux only: it reads /proc and /sys/fs/cgroup.
set -u

if [ $# -lt 2 ]; then
  echo "usage: memguard.sh <label> <command...>" >&2
  exit 2
fi
label=$1
shift
limit_mb=${MEMGUARD_LIMIT_MB:-2048}
interval=${MEMGUARD_INTERVAL:-0.5}
grace=${MEMGUARD_GRACE:-5}
method=${MEMGUARD_METHOD:-auto}
case "$limit_mb" in '' | *[!0-9]*) echo "memguard: MEMGUARD_LIMIT_MB must be a whole number of MiB" >&2; exit 2 ;; esac
limit_kb=$((limit_mb * 1024))

# RssAnon plus RssShmem, in kB, summed over every process whose session id is $1.
session_kb() {
  local sid=$1 total=0 stat rest s kb
  for stat in /proc/[0-9]*/stat; do
    rest=$(cat "$stat" 2>/dev/null) || continue
    # Field 6 is the session id. The command name in field 2 may hold spaces, so split after its ")".
    rest=${rest##*) }
    read -r _ _ _ s _ <<<"$rest"
    [ "$s" = "$sid" ] || continue
    kb=$(awk '/^RssAnon:|^RssShmem:/ { t += $2 } END { print t + 0 }' "${stat%/stat}/status" 2>/dev/null) || continue
    total=$((total + ${kb:-0}))
  done
  echo "$total"
}

# anon plus shmem, in kB, from the memory.stat in directory $1.
cgroup_kb() {
  awk '$1 == "anon" || $1 == "shmem" { t += $2 } END { print int(t / 1024) }' "$1/memory.stat" 2>/dev/null || echo 0
}

# The cgroup v2 directory of process $1.
cgroup_dir() {
  local line
  line=$(grep -m1 '^0::' "/proc/$1/cgroup" 2>/dev/null) || return 1
  echo "/sys/fs/cgroup${line#0::}"
}

use_cgroup=0
if [ "$method" != session ] && [ -f /sys/fs/cgroup/cgroup.controllers ] && command -v systemd-run >/dev/null 2>&1 \
  && timeout 10 systemd-run --user --scope --quiet --collect true >/dev/null 2>&1; then
  use_cgroup=1
elif [ "$method" = cgroup ]; then
  echo "memguard: MEMGUARD_METHOD=cgroup, but systemd-run --user --scope does not work here" >&2
  exit 2
fi

if [ "$use_cgroup" = 1 ]; then
  setsid systemd-run --user --scope --quiet --collect -- "$@" &
else
  setsid "$@" &
fi
pid=$!

# In cgroup mode, wait until the command has moved into its own scope. If that does not happen
# within a few seconds, or the scope has no memory accounting, measure the session instead.
cg=""
if [ "$use_cgroup" = 1 ]; then
  own=$(cgroup_dir $$)
  for _ in $(seq 1 50); do
    d=$(cgroup_dir "$pid") || break
    if [ "$d" != "$own" ] && [ "${d%.scope}" != "$d" ]; then
      cg=$d
      break
    fi
    sleep 0.1
  done
  if [ -z "$cg" ] || [ ! -f "$cg/memory.stat" ]; then
    cg=""
  fi
fi
how=session
[ -n "$cg" ] && how=cgroup

# Sends signal $1 to the command's process group and, in cgroup mode, to every process in its scope.
signal_all() {
  kill -"$1" -- -"$pid" 2>/dev/null
  if [ -n "$cg" ] && [ -f "$cg/cgroup.procs" ]; then
    while read -r p; do kill -"$1" "$p" 2>/dev/null; done <"$cg/cgroup.procs"
  fi
}

# True while any process other than the leader is left in the command's session or scope.
leftovers() {
  if [ -n "$cg" ]; then
    grep -q . "$cg/cgroup.procs" 2>/dev/null
  else
    ps -o pid= -s "$pid" 2>/dev/null | grep -q .
  fi
}

peak_kb=0
stopped=0
stopped_at=0
killed=0
while kill -0 "$pid" 2>/dev/null; do
  if [ -n "$cg" ]; then kb=$(cgroup_kb "$cg"); else kb=$(session_kb "$pid"); fi
  [ "$kb" -gt "$peak_kb" ] && peak_kb=$kb
  if [ "$stopped" = 0 ] && [ "$kb" -gt "$limit_kb" ]; then
    echo "memguard: $label reached $((kb / 1024)) MiB anon plus shmem, over the $limit_mb MiB limit, so it was stopped." >&2
    signal_all TERM
    stopped=1
    stopped_at=$SECONDS
  elif [ "$stopped" = 1 ] && [ "$killed" = 0 ] && [ $((SECONDS - stopped_at)) -ge "$grace" ]; then
    signal_all KILL
    killed=1
  fi
  sleep "$interval"
done
wait "$pid"
rc=$?
# A stopped command's children may outlive it. While any is left, its session id cannot be reused by
# another process, so signalling the group still reaches only what this command started.
if [ "$stopped" = 1 ]; then
  for _ in $(seq 1 $((grace * 10))); do
    leftovers || break
    sleep 0.1
  done
  leftovers && signal_all KILL
fi
[ "$stopped" = 1 ] && rc=137

echo "memguard: $label peaked at $((peak_kb / 1024)) MiB anon plus shmem ($how, limit $limit_mb MiB), exit $rc"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  {
    echo "| step | peak | limit | measured by | exit |"
    echo "|---|---|---|---|---|"
    echo "| ${label//|/\\|} | $((peak_kb / 1024)) MiB | $limit_mb MiB | $how | $rc |"
    echo
  } >>"$GITHUB_STEP_SUMMARY"
fi
exit "$rc"
