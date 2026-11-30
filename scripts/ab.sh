#!/usr/bin/env bash
# ab.sh: time two commands against each other on one machine, and say whether one is really faster.
#
#   scripts/ab.sh [options] '<command A>' '<command B>'
#
# Each round runs A once and B once and records each one's wall time. By default the order alternates
# (A B, then B A, ...), so a machine that slowly warms up or slows down affects both sides the same.
# At the end it prints every round, each side's median, and the change from A to B in percent.
#
# It claims a result only when the difference between the medians is bigger than the spread between
# rounds, where the spread is the larger of the two sides' ranges (slowest round minus fastest). When
# the difference is inside that spread, it says there is no clear difference and exits 3. Run more
# rounds, or quiet the machine, and try again.
#
# Options:
#   -n N          rounds (default 5)
#   -w N          warm-up runs of each command before timing, not recorded (default 1)
#   --sequential  all A rounds first, then all B rounds, instead of alternating
#   --dir-a DIR   run command A in DIR (for example a checkout of the old commit)
#   --dir-b DIR   run command B in DIR
#   -v            show the commands' output (hidden by default)
#
# Exit codes: 0 a clear result, 3 no clear difference, 1 a command failed, 2 bad usage.
# Needs only bash, date with %N (GNU coreutils) and awk.
set -u

rounds=5
warmup=1
order=interleaved
dir_a=.
dir_b=.
verbose=0
usage() { sed -n '2,/^set -u/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//' >&2; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    -n) rounds=${2:-}; shift 2 ;;
    -w) warmup=${2:-}; shift 2 ;;
    --sequential) order=sequential; shift ;;
    --interleaved) order=interleaved; shift ;;
    --dir-a) dir_a=${2:-}; shift 2 ;;
    --dir-b) dir_b=${2:-}; shift 2 ;;
    -v) verbose=1; shift ;;
    -h | --help) usage ;;
    --) shift; break ;;
    -*) echo "ab.sh: unknown option $1" >&2; usage ;;
    *) break ;;
  esac
done
[ $# -eq 2 ] || usage
cmd_a=$1
cmd_b=$2
case "$rounds" in '' | *[!0-9]* | 0 | 1 | 2) echo "ab.sh: -n needs a whole number of at least 3" >&2; exit 2 ;; esac
case "$warmup" in '' | *[!0-9]*) echo "ab.sh: -w needs a whole number" >&2; exit 2 ;; esac
[ -d "$dir_a" ] && [ -d "$dir_b" ] || { echo "ab.sh: --dir-a and --dir-b must be directories" >&2; exit 2; }
[ "$(date +%N)" != "%N" ] || { echo "ab.sh: this date has no %N; install GNU coreutils" >&2; exit 2; }

# Runs side $1 once and prints its wall time in milliseconds. Fails if the command fails.
run_once() {
  local cmd dir start end rc
  if [ "$1" = A ]; then cmd=$cmd_a dir=$dir_a; else cmd=$cmd_b dir=$dir_b; fi
  start=$(date +%s%N)
  if [ "$verbose" = 1 ]; then
    (cd "$dir" && bash -c "$cmd") >&2
  else
    (cd "$dir" && bash -c "$cmd") >/dev/null 2>&1
  fi
  rc=$?
  end=$(date +%s%N)
  if [ "$rc" != 0 ]; then
    echo "ab.sh: command $1 exited $rc: $cmd" >&2
    return 1
  fi
  awk -v s="$start" -v e="$end" 'BEGIN { printf "%.1f\n", (e - s) / 1e6 }'
}

for _ in $(seq 1 "$warmup"); do
  run_once A >/dev/null || exit 1
  run_once B >/dev/null || exit 1
done

times_a=()
times_b=()
if [ "$order" = sequential ]; then
  for i in $(seq 1 "$rounds"); do t=$(run_once A) || exit 1; times_a+=("$t"); done
  for i in $(seq 1 "$rounds"); do t=$(run_once B) || exit 1; times_b+=("$t"); done
else
  for i in $(seq 1 "$rounds"); do
    if [ $((i % 2)) = 1 ]; then
      t=$(run_once A) || exit 1; times_a+=("$t")
      t=$(run_once B) || exit 1; times_b+=("$t")
    else
      t=$(run_once B) || exit 1; times_b+=("$t")
      t=$(run_once A) || exit 1; times_a+=("$t")
    fi
  done
fi

echo "round  A ms        B ms"
for i in $(seq 0 $((rounds - 1))); do
  printf '%-6s %-9s %-9s\n' "$((i + 1))" "${times_a[$i]}" "${times_b[$i]}"
done

# median, min and max of the numbers on stdin
stats() { sort -g | awk '{ v[NR] = $1 } END { m = (NR % 2) ? v[(NR + 1) / 2] : (v[NR / 2] + v[NR / 2 + 1]) / 2; print m, v[1], v[NR] }'; }
read -r med_a min_a max_a < <(printf '%s\n' "${times_a[@]}" | stats)
read -r med_b min_b max_b < <(printf '%s\n' "${times_b[@]}" | stats)

awk -v ma="$med_a" -v mb="$med_b" -v la="$min_a" -v ha="$max_a" -v lb="$min_b" -v hb="$max_b" -v n="$rounds" -v o="$order" '
BEGIN {
  diff = mb - ma; adiff = diff < 0 ? -diff : diff
  ra = ha - la; rb = hb - lb; spread = ra > rb ? ra : rb
  pct = ma > 0 ? diff / ma * 100 : 0
  printf "A median %.1f ms (range %.1f), B median %.1f ms (range %.1f), %d rounds, %s\n", ma, ra, mb, rb, n, o
  if (adiff <= spread) {
    printf "no clear difference: the medians differ by %.1f ms (%+.1f%%), inside the %.1f ms spread between rounds\n", adiff, pct, spread
    exit 3
  }
  printf "B takes %.1f%% %s time than A (%+.1f ms), more than the %.1f ms spread between rounds\n", (pct < 0 ? -pct : pct), (diff < 0 ? "less" : "more"), diff, spread
}'
