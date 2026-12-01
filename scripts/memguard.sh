#!/usr/bin/env bash
# memguard.sh <label> <command...>
#
# Runs one command, records its peak memory, and stops that command (and only that command) if it
# passes a limit. When the command and every process it started have ended, it prints one summary
# line and, inside GitHub Actions, adds a row to the step summary and sets the outputs method,
# peak-mb, sample-ms and sample-ms-max. The exit code is the command's, or 137 when the guard
# stopped it, or 2 when MEMGUARD_METHOD=cgroup was asked for and cgroup mode can't run here.
#
# Memory is anonymous memory plus shared memory (shmem), in MiB. Two ways to measure it:
#
#   cgroup   The command runs in its own transient systemd scope (systemd-run --user --scope), and
#            the guard reads anon plus shmem from that cgroup's memory.stat. This counts everything
#            the command starts, even processes that leave its session, and files it writes to
#            tmpfs such as /dev/shm. The guard watches the scope until no process is left in it.
#   session  The command runs under a small Python wrapper that is a child subreaper, so every
#            process the command starts stays a descendant of the wrapper, even after its parent
#            exits or it calls setsid. Each sample reads every /proc/<pid>/stat in one awk call,
#            walks the tree down from the wrapper, and adds up RssAnon plus RssShmem for each
#            process in it. Shared pages are counted once per process, so this can read a little
#            high, and a file written to tmpfs counts only while a process has it mapped. Without
#            python3 the command runs directly; processes seen once are still followed, but one that
#            leaves the session and loses its parent between two samples is missed.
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
case "$method" in auto | cgroup | session) ;; *) echo "memguard: MEMGUARD_METHOD must be auto, cgroup or session" >&2; exit 2 ;; esac
limit_kb=$((limit_mb * 1024))

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# Runs the command given after the label argument as its only direct child, after making itself a child
# subreaper (prctl PR_SET_CHILD_SUBREAPER), so orphaned descendants are reparented to it instead
# of to init. It forwards TERM, INT and HUP to the command, waits until every descendant has ended,
# and exits with the command's status (128 plus the signal number when a signal ended it). It says
# so on stderr when the command ends while processes it started are still running.
reaper_py='
import ctypes, errno, os, signal, sys
try:
    ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0)
except Exception:
    pass
child = os.fork()
if child == 0:
    for s in (signal.SIGPIPE, signal.SIGXFSZ):
        signal.signal(s, signal.SIG_DFL)
    if signal.getsignal(signal.SIGINT) is signal.default_int_handler:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
    try:
        os.execvp(sys.argv[2], sys.argv[2:])
    except OSError as e:
        sys.stderr.write("memguard: cannot run %s: %s\n" % (sys.argv[2], e.strerror))
        os._exit(127 if e.errno == errno.ENOENT else 126)
def forward(sig, frame):
    try:
        os.kill(child, sig)
    except OSError:
        pass
for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(s, forward)
rc = 0
while True:
    try:
        pid, status = os.wait()
    except ChildProcessError:
        break
    if pid == child:
        rc = 128 + os.WTERMSIG(status) if os.WIFSIGNALED(status) else os.WEXITSTATUS(status)
        try:
            if os.waitpid(-1, os.WNOHANG) == (0, 0):
                sys.stderr.write("memguard: %s: the command ended; waiting for the processes it left running\n" % sys.argv[1])
        except ChildProcessError:
            break
sys.exit(rc)
'

# Reads one /proc/<pid>/stat path per line on stdin. Prints the kB of RssAnon plus RssShmem summed
# over the command's processes (leaving out the pid "skip", the wrapper), then each of those
# processes as pid:starttime. The command's processes are: the root pid and its session while the
# root is alive (root=-1 once it is gone),
# every process listed in "known" that still has the same start time, and all their descendants.
# getline is used for every file, so a process that exits during the scan is skipped, not fatal.
tree_awk='
BEGIN { n = split(known, k, " "); for (i = 1; i <= n; i++) keep[k[i]] = 1 }
{
  f = $0
  if ((getline line < f) <= 0) { close(f); next }
  close(f)
  p = f; sub(/^[/]proc[/]/, "", p); sub(/[/]stat$/, "", p)
  # The command name in field 2 may hold spaces and ")", so split after the last ") ".
  sub(/.*[)] /, "", line)
  split(line, s, " ")
  if (s[1] == "Z" || s[1] == "X") next
  ppid[p] = s[2]; id[p] = p ":" s[20]
  if (p == root || s[4] == root || (id[p] in keep)) want[p] = 1
}
END {
  do {
    added = 0
    for (p in ppid) if (!(p in want) && (ppid[p] in want)) { want[p] = 1; added = 1 }
  } while (added)
  total = 0; out = ""
  for (p in want) {
    st = "/proc/" p "/status"
    if (p != skip) {
      while ((getline l < st) > 0) if (l ~ /^Rss(Anon|Shmem):/) { split(l, a, " "); total += a[2] }
      close(st)
    }
    out = out " " id[p]
  }
  print total out
}
'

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

# Prints why cgroup mode can't run here, or nothing when it can. It starts one throwaway scope and
# checks, from inside it, that the scope is a separate cgroup with memory accounting.
cgroup_problem() {
  local out
  [ -f /sys/fs/cgroup/cgroup.controllers ] || { echo "this machine does not use cgroup v2"; return; }
  command -v systemd-run >/dev/null 2>&1 || { echo "systemd-run is not installed"; return; }
  # shellcheck disable=SC2016
  out=$(timeout 10 systemd-run --user --scope --quiet --collect -- sh -c '
    c=$(grep -m1 "^0::" /proc/self/cgroup) || { echo "no cgroup v2 entry in /proc/self/cgroup"; exit 1; }
    d=/sys/fs/cgroup${c#0::}
    case $d in *.scope) ;; *) echo "the command did not land in a scope ($d)"; exit 1 ;; esac
    [ -f "$d/memory.stat" ] || { echo "the scope has no memory accounting (memory controller not delegated)"; exit 1; }
  ' 2>&1) && return
  out=$(printf '%s' "${out:-no output}" | tr '\n' ' ' | cut -c1-200)
  echo "systemd-run --user --scope did not work: $out"
}

how=session
why=""
if [ "$method" != session ]; then
  problem=$(cgroup_problem)
  if [ -z "$problem" ]; then
    how=cgroup
  elif [ "$method" = cgroup ]; then
    echo "memguard: $label: MEMGUARD_METHOD=cgroup was set, but cgroup mode can't run here: $problem. The command was not run. Use MEMGUARD_METHOD=auto or session to measure by session instead." >&2
    exit 2
  else
    why="auto: cgroup unavailable, $problem"
  fi
fi

pid=""
cg=""
if [ "$how" = cgroup ]; then
  # The command writes its own cgroup to a file before it execs, so the guard learns its scope even
  # when the command exits at once and leaves only children behind.
  marker=$work/cgroup
  # shellcheck disable=SC2016
  setsid systemd-run --user --scope --quiet --collect -- \
    sh -c 'grep -m1 "^0::" /proc/self/cgroup >"$0.tmp" && mv "$0.tmp" "$0"; exec "$@"' "$marker" "$@" &
  pid=$!
  for _ in $(seq 1 100); do
    [ -s "$marker" ] && break
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.1
  done
  problem=""
  if [ -s "$marker" ]; then
    line=$(cat "$marker")
    cg=/sys/fs/cgroup${line#0::}
    if [ "${cg%.scope}" = "$cg" ] || [ "$cg" = "$(cgroup_dir $$)" ]; then
      problem="the command did not land in its own scope ($cg)"
    elif [ -d "$cg" ] && [ ! -f "$cg/memory.stat" ]; then
      problem="the command's scope has no memory accounting"
    fi
  elif kill -0 "$pid" 2>/dev/null; then
    problem="the command did not report its scope within 10 seconds"
  else
    problem="systemd-run did not start the command"
  fi
  if [ -n "$problem" ]; then
    cg=""
    started=1
    [ -s "$marker" ] || kill -0 "$pid" 2>/dev/null || started=0
    if [ "$method" = cgroup ] || [ "$started" = 0 ]; then
      # Stop whatever did start, so a forced cgroup run never goes on unmeasured.
      if [ "$started" = 1 ]; then
        kill -TERM -- -"$pid" 2>/dev/null
        for _ in $(seq 1 $((grace * 10))); do kill -0 "$pid" 2>/dev/null || break; sleep 0.1; done
        kill -KILL -- -"$pid" 2>/dev/null
      fi
      wait "$pid" 2>/dev/null
      if [ "$method" = cgroup ]; then
        echo "memguard: $label: MEMGUARD_METHOD=cgroup was set, but cgroup mode failed: $problem." >&2
        exit 2
      fi
      # auto, and the command never ran: run it by session below.
      pid=""
    fi
    how=session
    why="auto: cgroup failed, $problem"
  fi
fi

reaped=0
if [ -z "$pid" ]; then
  if command -v python3 >/dev/null 2>&1; then
    setsid python3 -c "$reaper_py" "$label" "$@" &
    reaped=1
  else
    setsid "$@" &
    why="${why:+$why; }no python3, so a process that leaves the session after its parent exits can be missed"
  fi
  pid=$!
fi
[ "$how" = cgroup ] && cg_procs=$cg/cgroup.procs

# The command's processes from the last session sample, as pid:starttime.
members=""

# Sends signal $1 to the command's processes and then to its process group.
signal_all() {
  local m p
  if [ "$how" = cgroup ]; then
    while read -r p; do kill -"$1" "$p" 2>/dev/null; done <"$cg_procs" 2>/dev/null
  else
    for m in $members; do
      p=${m%%:*}
      [ "$p" = "$pid" ] || kill -"$1" "$p" 2>/dev/null
    done
  fi
  kill -"$1" -- -"$pid" 2>/dev/null
}

peak_kb=0
stopped=0
stopped_at=0
samples=0
sample_us=0
sample_max_us=0
told=0
while :; do
  t0=${EPOCHREALTIME:-}
  t0=${t0//[!0-9]/}
  if [ "$how" = cgroup ]; then
    kb=$(cgroup_kb "$cg")
    if kill -0 "$pid" 2>/dev/null || grep -q . "$cg_procs" 2>/dev/null; then alive=1; else alive=0; fi
  else
    root=-1
    kill -0 "$pid" 2>/dev/null && root=$pid
    skip=-1
    [ "$reaped" = 1 ] && skip=$pid
    read -r kb members < <(printf '%s\n' /proc/[0-9]*/stat | awk -v root="$root" -v skip="$skip" -v known="$members" "$tree_awk")
    if [ -n "$members" ]; then alive=1; else alive=0; fi
  fi
  t1=${EPOCHREALTIME:-}
  t1=${t1//[!0-9]/}
  if [ -n "$t0" ] && [ -n "$t1" ]; then
    d=$((t1 - t0))
    samples=$((samples + 1))
    sample_us=$((sample_us + d))
    [ "$d" -gt "$sample_max_us" ] && sample_max_us=$d
  fi
  kb=${kb:-0}
  [ "$kb" -gt "$peak_kb" ] && peak_kb=$kb
  [ "$alive" = 1 ] || break
  if [ "$stopped" = 0 ] && [ "$kb" -gt "$limit_kb" ]; then
    echo "memguard: $label reached $((kb / 1024)) MiB anon plus shmem, over the $limit_mb MiB limit, so it was stopped." >&2
    signal_all TERM
    stopped=1
    stopped_at=$SECONDS
  elif [ "$stopped" = 1 ] && [ $((SECONDS - stopped_at)) -ge "$grace" ]; then
    # Repeated on every sample after the grace period, to catch anything forked in between.
    signal_all KILL
  fi
  # The wrapper says this itself; without it, the guard does.
  if [ "$reaped" = 0 ] && [ "$stopped" = 0 ] && [ "$told" = 0 ] && ! kill -0 "$pid" 2>/dev/null; then
    echo "memguard: $label: the command ended; waiting for the processes it left running." >&2
    told=1
  fi
  sleep "$interval"
done
wait "$pid"
rc=$?
[ "$stopped" = 1 ] && rc=137

measured=$how
[ -n "$why" ] && measured="$how ($why)"
timing=""
avg_ms=""
max_ms=""
if [ "$samples" -gt 0 ]; then
  avg_ms=$((sample_us / samples / 1000))
  max_ms=$((sample_max_us / 1000))
  timing="; $samples samples, $avg_ms ms each on average, $max_ms ms at most"
fi
echo "memguard: $label peaked at $((peak_kb / 1024)) MiB anon plus shmem ($measured, limit $limit_mb MiB), exit $rc$timing"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  row_measured=$(printf '%s' "$measured" | tr '\n' ' ')
  {
    echo "| step | peak | limit | measured by | exit |"
    echo "|---|---|---|---|---|"
    echo "| ${label//|/\\|} | $((peak_kb / 1024)) MiB | $limit_mb MiB | ${row_measured//|/\\|} | $rc |"
    echo
  } >>"$GITHUB_STEP_SUMMARY"
fi
if [ -n "${GITHUB_OUTPUT:-}" ]; then
  {
    echo "method=$how"
    echo "peak-mb=$((peak_kb / 1024))"
    echo "sample-ms=$avg_ms"
    echo "sample-ms-max=$max_ms"
  } >>"$GITHUB_OUTPUT"
fi
exit "$rc"
