#!/usr/bin/env bash
# Installs several GitHub Actions runners on one Linux machine as systemd services that share fixed limits.
# Run as root on a systemd machine with nftables. Reads a runner registration token from stdin and never
# prints it. Settings come from the environment:
#
#   RUNNER_URL      required, the org or repo URL, for example https://github.com/my-org
#   RUNNER_LABELS   required, extra labels, for example my-ci
#   RUNNERS         number of runners (default 4)
#   CI_USER         the group the runners share (default ci-runner). Runner N runs as its own user CI_USER-N,
#                   whose primary group is CI_USER. None gets sudo or a login shell
#   ROOT            where runners live (default /srv/ci-runners)
#   CPU_QUOTA       CPU cap shared by all runners, as systemd CPUQuota (default 1600%, 16 cores)
#   MEM_MAX         memory cap shared by all runners (default 16G)
#   SHM_SIZE        size of each runner's own /dev/shm, which holds its Postgres (default 4G); it counts
#                   against MEM_MAX while in use
#   PG_PORT_BASE    runner N gets Postgres port PG_PORT_BASE+N (default 55430)
#   HIDE_PATHS      space-separated paths the runners must not see, for example other services' data
#   FENCE_MARK      packet mark for the fence (default 0x5c00 plus the CI user's uid modulo 256); each
#                   fence on one machine needs its own
#
#   install.sh --check   change nothing; say whether every runner runs as its own user (no token needed)
#
# One install of this script per machine. Its table, files, slice and units have fixed names, so running it
# again updates that install. It refuses to run when that install belongs to another CI_USER. Another
# tool's fence can share the machine as long as it uses a different packet mark.
#
# What you get:
#   ci-runners.slice           one cap for all runners, with low CPU and IO weight so the machine's other work comes first
#   ci-runners-anchor.service  one sleeping process that keeps the slice's cgroup in place for the fence
#   ci-runners-nft.service     the CI user reaches the internet, its own Postgres ports and servers its own jobs
#                              start; no private ranges, no tailnet, no other loopback service
#   ci-runner@N.service        one sandboxed service per runner; systemd restarts it if it stops
#   $ROOT/home/runner-N        each runner's own HOME, so tools that install into HOME (pnpm/action-setup,
#                              npm, pip, Playwright) never clear another runner's files mid-job
#   CI_USER-N                  each runner's own user. Its folder and HOME are mode 0700, its service can write
#                              only those two (ci-runner@N.service.d/isolate.conf) and sees no other user's
#                              processes (ProtectProc=invisible). A job on one runner can't read another
#                              runner's environment, checkout, tools or registration key. The installer
#                              refuses to run a runner as the shared CI_USER.
set -euo pipefail
: "${RUNNER_URL:?set RUNNER_URL}" "${RUNNER_LABELS:?set RUNNER_LABELS}"
RUNNERS=${RUNNERS:-4}
CI_USER=${CI_USER:-ci-runner}
ROOT=${ROOT:-/srv/ci-runners}
CPU_QUOTA=${CPU_QUOTA:-1600%}
MEM_MAX=${MEM_MAX:-16G}
SHM_SIZE=${SHM_SIZE:-4G}
PG_PORT_BASE=${PG_PORT_BASE:-55430}
HIDE_PATHS=${HIDE_PATHS:-}
# The packet mark the fence uses to pass a job's loopback traffic to its own servers. Every nftables
# table on the machine sees every packet, and each rejects marked packets it doesn't own, so two
# fences on one machine must use different marks. Keep it below 0x10000; Tailscale uses higher bits.
FENCE_MARK=${FENCE_MARK:-}
VER=2.338.2
SHA=baebf204307bac6193480852732f0aba2ae97b6c5597c244f4d5558390147c40
HERE=$(cd "$(dirname "$0")" && pwd)

# ---- the isolation check: every runner its own user, HOME and 0700 folder
check() {
  local bad=0 i u line
  for i in $(seq 1 "$RUNNERS"); do
    u=$(systemctl show -p User --value "ci-runner@$i.service")
    line="runner $i: user $u"
    [ "$u" = "$CI_USER-$i" ] || { line="$line (want $CI_USER-$i)"; bad=1; }
    [ "$(systemctl show -p ProtectProc --value "ci-runner@$i.service")" = invisible ] || { line="$line, ProtectProc not invisible"; bad=1; }
    [ "$(stat -c '%U %a' "$ROOT/runner-$i" 2>/dev/null)" = "$CI_USER-$i 700" ] || { line="$line, folder not $CI_USER-$i 0700"; bad=1; }
    [ "$(stat -c '%U %a' "$ROOT/home/runner-$i" 2>/dev/null)" = "$CI_USER-$i 700" ] || { line="$line, HOME not $CI_USER-$i 0700"; bad=1; }
    echo "$line"
  done
  grep -q "meta skgid != \"$CI_USER\" accept" /etc/ci-runners.nft || { echo "the fence doesn't match the group $CI_USER"; bad=1; }
  [ "$bad" = 0 ] && echo "every runner is isolated"
  return "$bad"
}
if [ "${1:-}" = --check ]; then check; exit $?; fi

read -r TOKEN
[ -n "$TOKEN" ] || { echo "no registration token on stdin" >&2; exit 1; }

# ---- user and helpers
# Check for another install first, so a refused run leaves no new user behind.
if [ -f /etc/systemd/system/ci-runner@.service ] && ! grep -qx "User=$CI_USER" /etc/systemd/system/ci-runner@.service; then
  echo "this machine already has an install for another CI user; one install per machine" >&2; exit 1
fi
id "$CI_USER" >/dev/null 2>&1 || useradd --system --home-dir "$ROOT/home" --shell /usr/sbin/nologin --user-group "$CI_USER"
# One user per runner, all in the group CI_USER. The fence and the slice anchor work on that group.
for i in $(seq 1 "$RUNNERS"); do
  id "$CI_USER-$i" >/dev/null 2>&1 || \
    useradd --system --gid "$CI_USER" --home-dir "$ROOT/home/runner-$i" --no-create-home --shell /usr/sbin/nologin "$CI_USER-$i"
  if [ "$(id -u "$CI_USER-$i")" = "$(id -u "$CI_USER")" ] || [ "$(id -gn "$CI_USER-$i")" != "$CI_USER" ]; then
    echo "$CI_USER-$i must be its own user with the primary group $CI_USER; refusing" >&2; exit 1
  fi
done
[ -n "$FENCE_MARK" ] || FENCE_MARK=$((0x5c00 + $(id -u "$CI_USER") % 256))
# Accept decimal or hex in any case, and compare in the form nft prints.
FENCE_MARK=$(printf '0x%x' "$((FENCE_MARK))")
[ $((FENCE_MARK)) -gt 0 ] && [ $((FENCE_MARK)) -lt $((0x10000)) ] || { echo "FENCE_MARK must be between 1 and 0xffff" >&2; exit 1; }
ruleset=$(nft list ruleset) || { echo "could not read the nftables ruleset" >&2; exit 1; }
others=$(awk '/^table inet ci_runners /{skip=1} !skip{print} skip&&/^}/{skip=0}' <<<"$ruleset")
if grep -qiE "mark (set )?0x0*${FENCE_MARK#0x}( |$)" <<<"$others"; then
  echo "another nftables table already uses mark $FENCE_MARK; set FENCE_MARK to a free one" >&2; exit 1
fi
install -d -o "$CI_USER" -g "$CI_USER" -m 750 "$ROOT" "$ROOT/home" "$ROOT/dist"
install -d -o root -g "$CI_USER" -m 750 "$ROOT/bin"
install -o root -g root -m 755 "$HERE/pg-throwaway" "$HERE/job-hook.sh" "$ROOT/bin/"

# ---- runner package, checked against its published sha256
pkg="$ROOT/dist/actions-runner-linux-x64-$VER.tar.gz"
if [ ! -f "$pkg" ]; then
  curl -fsSL -o "$pkg.part" "https://github.com/actions/runner/releases/download/v$VER/actions-runner-linux-x64-$VER.tar.gz"
  echo "$SHA  $pkg.part" | sha256sum -c --quiet - || { rm -f "$pkg.part"; echo "runner package checksum mismatch" >&2; exit 1; }
  mv "$pkg.part" "$pkg"
fi

# ---- one shared cap
cat > /etc/systemd/system/ci-runners.slice <<EOF
[Slice]
CPUQuota=$CPU_QUOTA
CPUWeight=20
IOWeight=20
MemoryMax=$MEM_MAX
TasksMax=8192
EOF

# ---- egress fence for the CI user
last=$((PG_PORT_BASE + RUNNERS))
cat > /etc/ci-runners.nft <<EOF
table inet ci_runners
delete table inet ci_runners
table inet ci_runners {
  chain out {
    type filter hook output priority 0; policy accept;
    # Every runner user has the primary group CI_USER, so the fence matches the group.
    meta skgid != "$CI_USER" accept
    # Replies on connections already allowed, including the job's Postgres answering its own client.
    # Without this line the reject rules below drop those replies and the job hangs.
    ct state established,related accept
    oifname "lo" udp dport 53 accept
    oifname "lo" tcp dport { 53, $((PG_PORT_BASE + 1))-$last } accept
    # Other loopback traffic from the CI user is marked here and decided in the input chain, where the
    # receiving socket is known. A socket inside the runner slice, such as a test's own server, is allowed.
    oifname "lo" meta mark set $FENCE_MARK accept
    ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, 169.254.0.0/16 } reject
    ip6 daddr { fc00::/7, fe80::/10 } reject
  }
  chain in {
    type filter hook input priority 0; policy accept;
    # A dash in a slice name means nesting, so systemd puts ci-runners.slice inside ci.slice.
    iifname "lo" meta mark $FENCE_MARK socket cgroupv2 level 2 "ci.slice/ci-runners.slice" accept
    iifname "lo" meta mark $FENCE_MARK reject
  }
}
EOF
# systemd creates a slice's cgroup only while a process runs in it, and nft resolves the cgroup in the
# fence to its id when the rules load. With no process in the slice, the load fails with "cgroupv2 path
# fails", so a fresh install or a reboot leaves no fence. If the cgroup were deleted and made again later,
# the loaded rule would point at the old id. This service holds one sleeping process in the slice, so the
# cgroup exists before the fence loads and keeps the same id while the runners restart.
cat > /etc/systemd/system/ci-runners-anchor.service <<EOF
[Unit]
Description=Keeps the CI runner slice's cgroup in place for the egress fence

[Service]
Slice=ci-runners.slice
User=$CI_USER
Group=$CI_USER
ExecStart=/usr/bin/sleep infinity
Restart=always
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
PrivateNetwork=yes
CapabilityBoundingSet=

[Install]
WantedBy=multi-user.target
EOF
cat > /etc/systemd/system/ci-runners-nft.service <<'EOF'
[Unit]
Description=Egress fence for the CI runner user
# The fence names the slice's cgroup, which the anchor keeps in place. BindsTo reloads the fence when the
# anchor restarts, and the runners require the fence, so a runner never runs unfenced.
BindsTo=ci-runners-anchor.service
PartOf=ci-runners-anchor.service
After=ci-runners-anchor.service
# nftables.service flushes the whole ruleset when it starts or reloads. Load after it, and reload with it.
After=nftables.service
PartOf=nftables.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f /etc/ci-runners.nft
ExecStop=-/usr/sbin/nft delete table inet ci_runners

[Install]
WantedBy=multi-user.target
EOF

# ---- one service per runner
hide=""; for p in $HIDE_PATHS; do hide="$hide -$p"; done
cat > /etc/systemd/system/ci-runner@.service <<EOF
[Unit]
Description=GitHub Actions runner %i
After=network-online.target ci-runners-nft.service
Wants=network-online.target
Requires=ci-runners-nft.service

[Service]
Slice=ci-runners.slice
User=$CI_USER
Group=$CI_USER
WorkingDirectory=$ROOT/runner-%i
# Each runner has its own HOME. With one shared HOME, a tool that clears a folder there at the start of a
# job (pnpm/action-setup clears ~/setup-pnpm) deleted the folder another runner's job was using.
Environment=HOME=$ROOT/home/runner-%i
# The runner reads .path only when bin/runsvc.sh starts it. This unit starts run.sh, so without this line
# jobs get systemd's default PATH and can't find pg-throwaway or cargo (found on swarm-fsn1, 2026-12-04).
Environment=PATH=$ROOT/home/runner-%i/.cargo/bin:$ROOT/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=$ROOT/runner-%i/run.sh
Restart=always
RestartSec=5
KillSignal=SIGINT
TimeoutStopSec=90
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=$ROOT
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
# PrivateDevices still shares the machine's /dev/shm, so every runner would see every other runner's
# Postgres files. Each runner gets its own, and one job's cleanup can't reach another job's database.
TemporaryFileSystem=/dev/shm:size=$SHM_SIZE,mode=1777
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
RestrictSUIDSGID=yes
RestrictNamespaces=yes
LockPersonality=yes
RestrictRealtime=yes
CapabilityBoundingSet=
AmbientCapabilities=
InaccessiblePaths=-/etc/sudoers.d$hide

[Install]
WantedBy=multi-user.target
EOF
# Each runner's own user, and nothing it can write or see beyond its folder and HOME.
for i in $(seq 1 "$RUNNERS"); do
  mkdir -p "/etc/systemd/system/ci-runner@$i.service.d"
  cat > "/etc/systemd/system/ci-runner@$i.service.d/isolate.conf" <<EOF
[Service]
User=$CI_USER-%i
Group=$CI_USER
ReadWritePaths=
ReadWritePaths=$ROOT/runner-%i $ROOT/home/runner-%i
ProtectProc=invisible
EOF
done
systemctl daemon-reload
for i in $(seq 1 "$RUNNERS"); do
  if [ "$(systemctl show -p User --value "ci-runner@$i.service")" != "$CI_USER-$i" ]; then
    echo "runner $i would run as the shared user $CI_USER; refusing" >&2; exit 1
  fi
done
systemctl enable --now ci-runners-anchor.service
systemctl enable --now ci-runners-nft.service
systemctl restart ci-runners-nft.service

for i in $(seq 1 "$RUNNERS"); do
  d=$ROOT/runner-$i
  h=$ROOT/home/runner-$i
  u=$CI_USER-$i
  install -d -o "$u" -g "$CI_USER" -m 700 "$h"
  # Runner 2.33x and later renames .runner to .runner_migrated after its first start. Checking .runner
  # alone made a rerun of this script try to register again, and config.sh refused: "already configured".
  if [ ! -f "$d/.runner" ] && [ ! -f "$d/.runner_migrated" ]; then
    install -d -o "$u" -g "$CI_USER" -m 700 "$d"
    runuser -u "$u" -- tar -xzf "$pkg" -C "$d"
    # The token goes in through the environment. On the command line (--token) any local user could read
    # it from /proc for as long as config.sh runs; a process environment is readable only by its owner and root.
    (cd "$d" && ACTIONS_RUNNER_INPUT_TOKEN="$TOKEN" runuser -u "$u" -w ACTIONS_RUNNER_INPUT_TOKEN -- \
       env HOME="$h" ./config.sh --unattended --url "$RUNNER_URL" \
       --name "$(hostname -s)-$i" --labels "$RUNNER_LABELS" --work _work --replace >/dev/null)
  elif [ "$(stat -c %U "$d")" != "$u" ]; then
    # A runner from an older install belongs to the shared user. Move it to its own user while it is
    # stopped. Its registration files change owner and are not read.
    systemctl stop "ci-runner@$i.service"
    chown -R "$u:$CI_USER" "$d" "$h"
  fi
  chmod 700 "$d" "$h"
  # config.sh writes .env and .path from the environment it ran in, so write both here, after config.sh.
  # Jobs get their PATH from the unit's Environment=PATH; .path keeps the same value for runsvc.sh.
  printf 'CI_RUNNER_N=%s\nCI_PG_PORT=%s\nACTIONS_RUNNER_HOOK_JOB_STARTED=%s\nACTIONS_RUNNER_HOOK_JOB_COMPLETED=%s\nRUNNER_TOOL_CACHE=%s\nLANG=C.UTF-8\n' \
    "$i" "$((PG_PORT_BASE + i))" "$ROOT/bin/job-hook.sh" "$ROOT/bin/job-hook.sh" "$d/_work/_tool" > "$d/.env"
  printf '%s\n' "$h/.cargo/bin:$ROOT/bin:/usr/local/bin:/usr/bin:/bin" > "$d/.path"
  chown "$u:$CI_USER" "$d/.env" "$d/.path"
  systemctl enable "ci-runner@$i.service" >/dev/null
  systemctl restart "ci-runner@$i.service"
done
unset TOKEN
sleep 5
for i in $(seq 1 "$RUNNERS"); do printf 'runner %s: %s\n' "$i" "$(systemctl is-active "ci-runner@$i")"; done
check || { echo "isolation check failed" >&2; exit 1; }
