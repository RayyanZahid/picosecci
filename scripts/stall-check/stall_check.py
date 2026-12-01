#!/usr/bin/env python3
"""stall_check.py: say when a GitHub Actions job waits on self-hosted runners that are not taking it.

A self-hosted runner whose listener has lost its connection to GitHub can still show as online and
idle while jobs for its label sit queued. Run this every minute (systemd/ has a service and a timer).
It reads GitHub with GET requests only and writes one line per event to standard output (the journal,
under systemd) and, if STALL_LOG is set, to a log file. By default it restarts nothing and the restart
command in a line is for a person to run. With STALL_RESTART=1 it restarts the runner's unit itself.

One line per event:
  STALL           a job has waited STALL_WAIT_S seconds while a labelled runner is online and not busy
  OFFLINE         a job has waited STALL_WAIT_S seconds with every labelled runner offline
  LABEL           no runner carries the label, so no job for it can start
  READ_FAILED     three reads in a row failed, so this check cannot see the queue
  CLEARED         the last STALL, OFFLINE, LABEL or READ_FAILED has ended
  RESTART         (STALL_RESTART=1) the check restarted a runner's unit
  RESTART_FAILED  (STALL_RESTART=1) the restart command failed

Settings, from the environment:
  STALL_ORG            the organization or user that owns the repositories (required)
  STALL_REPO           the repository name, without the owner. Left empty with the org scope, every
                       repository in the organization is watched (the first 100, archived ones skipped)
  STALL_LABEL          the runner label to watch (required)
  STALL_RUNNER_SCOPE   org (runners registered to the organization, the default) or repo
  STALL_WAIT_S         seconds a job may wait before a STALL or OFFLINE line (default 300)
  STALL_UNIT           the runner's systemd unit name, with {org}, {repo}, {runner} and {n} (the number
                       at the end of the runner's name) filled in (default
                       actions.runner.{org}.{runner}.service, what the runner's svc.sh names an
                       organization runner; a repository runner is actions.runner.{org}-{repo}.{runner}.service)
  STALL_RESTART        1 to restart a stalled or offline runner's unit with systemctl try-restart, which
                       leaves a unit someone stopped alone (default 0: only log)
  STALL_RESTART_RUNNERS  a regular expression the whole runner name must match before it is restarted
                       (required with STALL_RESTART=1), so the check only touches runners on its own machine
  STALL_RESTART_COOLDOWN_S  seconds between two restarts of one runner (default 600)
  STALL_TOKEN_FILE     a file holding a read-only token (default $CREDENTIALS_DIRECTORY/gh-token,
                       which systemd's LoadCredential provides)
  STALL_STATE          the state file (required)
  STALL_LOG            a log file to append to as well (optional)
  STALL_API            the API base (default https://api.github.com)

The token is read from its file, sent only in the Authorization header, and never printed or logged.
Exit code 0, or 1 while reads are failing.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

READ_FAILS = 3
NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
UNIT = re.compile(r"^[A-Za-z0-9_.@:-]+$")


class ReadFailed(Exception):
    pass


class Config:
    def __init__(self, org, repo, label, scope="org", wait_s=300, unit="actions.runner.{org}.{runner}.service",
                 restart=False, restart_runners="", cooldown_s=600):
        for what, value in (("STALL_ORG", org), ("STALL_LABEL", label)):
            if not value or not NAME.match(value):
                raise ValueError(f"{what} must be set, using letters, digits, dot, dash and underscore only")
        if scope not in ("org", "repo"):
            raise ValueError("STALL_RUNNER_SCOPE must be org or repo")
        if repo and not NAME.match(repo):
            raise ValueError("STALL_REPO must use letters, digits, dot, dash and underscore only")
        if not repo and scope == "repo":
            raise ValueError("STALL_REPO must be set with the repo scope")
        self.org, self.repo, self.label, self.scope = org, repo, label, scope
        self.wait_s = int(wait_s)
        self.unit = unit
        self.restart = bool(restart)
        self.cooldown_s = int(cooldown_s)
        self.restart_runners = None
        if self.restart:
            if not restart_runners:
                raise ValueError("STALL_RESTART_RUNNERS must be set with STALL_RESTART=1")
            self.restart_runners = re.compile(restart_runners)

    @classmethod
    def from_env(cls, env):
        return cls(
            env.get("STALL_ORG", ""),
            env.get("STALL_REPO", ""),
            env.get("STALL_LABEL", ""),
            env.get("STALL_RUNNER_SCOPE") or "org",
            env.get("STALL_WAIT_S") or 300,
            env.get("STALL_UNIT") or "actions.runner.{org}.{runner}.service",
            (env.get("STALL_RESTART") or "0") == "1",
            env.get("STALL_RESTART_RUNNERS", ""),
            env.get("STALL_RESTART_COOLDOWN_S") or 600,
        )

    @property
    def full_repo(self):
        return f"{self.org}/{self.repo}"

    def runners_path(self):
        if self.scope == "repo":
            return f"/repos/{self.full_repo}/actions/runners?per_page=100"
        return f"/orgs/{self.org}/actions/runners?per_page=100"

    def repos_path(self):
        return f"/orgs/{self.org}/repos?type=all&per_page=100"

    def runs_path(self, status, repo=None):
        return f"/repos/{self.org}/{repo or self.repo}/actions/runs?status={status}&per_page=100"

    def jobs_path(self, run_id, repo=None):
        return f"/repos/{self.org}/{repo or self.repo}/actions/runs/{int(run_id)}/jobs?filter=latest&per_page=100"


def plain(value):
    """A name from GitHub, reduced to a short plain token, so a log line cannot be forged or carry much."""
    return re.sub(r"[^A-Za-z0-9_.:-]", "_", str(value))[:60] or "?"


def seconds(stamp):
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def http_get(base, token):
    def get(path):
        request = urllib.request.Request(base + path, method="GET", headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "picosecci-stall-check",
        })
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.load(response)
        except (urllib.error.URLError, OSError, ValueError) as e:
            # Only the kind of failure: an exception's text is never logged.
            raise ReadFailed(type(e).__name__) from None
    return get


def watched_repos(cfg, get):
    if cfg.repo:
        return [cfg.repo]
    return [r["name"] for r in get(cfg.repos_path()) if not r.get("archived") and NAME.match(r.get("name", ""))]


def queued_jobs(cfg, get):
    """Queued jobs for the label, and the names of the runners running a job. A run that has started
    some jobs is in_progress while others wait, so both kinds of run are read."""
    jobs, running = [], set()
    for repo in watched_repos(cfg, get):
        seen = set()
        for status in ("queued", "in_progress"):
            for run in get(cfg.runs_path(status, repo))["workflow_runs"]:
                run_id = int(run["id"])
                if run_id in seen:
                    continue
                seen.add(run_id)
                for job in get(cfg.jobs_path(run_id, repo))["jobs"]:
                    if job.get("status") == "queued" and cfg.label in job.get("labels", []):
                        jobs.append({**job, "_repo": repo})
                    elif job.get("status") == "in_progress" and job.get("runner_name"):
                        running.add(job["runner_name"])
    return jobs, running


def unit_for(cfg, runner):
    name = plain(runner)
    number = re.search(r"(\d+)$", name)
    return cfg.unit.format(org=cfg.org, repo=cfg.repo, runner=name, n=number.group(1) if number else "")


def advice(cfg, runner):
    unit = unit_for(cfg, runner)
    return f"restart=sudo systemctl restart {unit} undo=sudo systemctl start {unit} (if it stays down)"


def systemctl_restart(unit):
    """Restart a unit that is running, leaving one someone stopped alone. Returns (ok, detail)."""
    if not UNIT.match(unit):
        return False, "bad_unit_name"
    try:
        done = subprocess.run(["systemctl", "try-restart", unit], capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, type(e).__name__
    return done.returncode == 0, f"rc={done.returncode}"


def restarts(cfg, now, state, candidates, restart):
    """Restart each candidate runner the settings allow and the cooldown permits. Returns lines."""
    lines = []
    last = dict(state.get("restarted") or {})
    for r in candidates:
        name = r.get("name") or ""
        if not cfg.restart_runners.fullmatch(name):
            continue
        if now - last.get(name, 0) < cfg.cooldown_s:
            continue
        unit = unit_for(cfg, name)
        ok, detail = restart(unit)
        last[name] = now
        lines.append(f"{'RESTART' if ok else 'RESTART_FAILED'} runner={plain(name)} unit={unit} {detail}")
    # Forget runners whose cooldown is long over, so the state stays small.
    state["restarted"] = {k: v for k, v in last.items() if now - v < 10 * cfg.cooldown_s}
    return lines


def check(cfg, now, state, get, restart=systemctl_restart):
    """One tick. Returns the new state and the lines to log."""
    lines = []
    try:
        runners = get(cfg.runners_path())["runners"]
        labelled = [r for r in runners if cfg.label in [x.get("name") for x in r.get("labels", [])]]
        # With every labelled runner busy nothing can be a stall in one repository, so the queue is not
        # read. Watching a whole organization, the queue is always read: a runner whose listener froze
        # after GitHub handed it a job shows busy, though no job is running on it.
        free = [r for r in labelled if r.get("status") != "online" or not r.get("busy")]
        jobs, running = queued_jobs(cfg, get) if (free or not cfg.repo) and labelled else ([], set())
    except (ReadFailed, KeyError, TypeError, ValueError):
        fails = state.get("fails", 0) + 1
        new = {**state, "fails": fails}
        if fails == READ_FAILS and state.get("open") != "READ_FAILED":
            new["open"] = "READ_FAILED"
            lines.append(f"READ_FAILED {fails} reads in a row failed, so this check cannot see the queue")
        return new, lines

    new = {"since": state.get("since"), "kind": state.get("kind"), "open": state.get("open")}
    if state.get("restarted"):
        new["restarted"] = state["restarted"]
    # A job can only run on a runner that carries every label it asks for, so a job pinned to one
    # runner is not a stall because some other runner with the watched label sits idle.
    def working(r):
        # Busy as GitHub says, and, when every repository is watched, named by a running job.
        return r.get("busy") and (cfg.repo or r.get("name") in running)

    def fits(job):
        want = {str(x).lower() for x in job.get("labels", [])}
        return [r for r in labelled if want <= {str(x.get("name")).lower() for x in r.get("labels", [])}]

    stalled, offline, idle, dark = [], [], [], []
    for job in jobs:
        able = fits(job)
        free_now = [r for r in able if r.get("status") == "online" and not working(r)]
        if free_now:
            stalled.append(job)
            idle += [r for r in free_now if r not in idle]
        elif able and not any(r.get("status") == "online" for r in able):
            offline.append(job)
            dark += [r for r in able if r not in dark]
    if not labelled:
        kind, waiting = "LABEL", []
    elif stalled:
        kind, waiting = "STALL", stalled
    elif offline:
        kind, waiting = "OFFLINE", offline
    else:
        kind, waiting = None, []
    # The runner a line names: an idle one for a stall, since that is the one not taking work.
    named = (idle or dark or [{}])[0]

    if kind != new["kind"]:
        # A frozen listener often shows idle (or busy with no job) first and offline a minute later.
        # The job has waited the whole time, so the clock keeps running across that change.
        if not {kind, new["kind"]} <= {"STALL", "OFFLINE"}:
            new["since"] = now
        new["kind"] = kind
    waited = now - new["since"] if kind else 0

    if new["open"] == "READ_FAILED":
        lines.append("CLEARED READ_FAILED")
        new["open"] = None

    label = plain(cfg.label)
    if kind == "LABEL" and new["open"] != "LABEL":
        new["open"] = "LABEL"
        lines.append(f"LABEL the {label} label is on no runner, so no {label} job can start")
    elif kind in ("STALL", "OFFLINE") and waited >= cfg.wait_s and new["open"] != kind:
        new["open"] = kind
        job = min(waiting, key=lambda j: j["created_at"])
        state_text = "idle" if kind == "STALL" else "offline"
        if kind == "STALL" and named.get("busy"):
            state_text = "busy_without_job"
        lines.append(
            f"{kind} label={label} job={plain(job.get('name'))} run={int(job['run_id'])} "
            f"repo={plain(job.get('_repo', cfg.repo))} queued_s={int(now - seconds(job['created_at']))} "
            f"runner={plain(named.get('name'))} {state_text}_s={int(waited)} jobs_queued={len(jobs)} "
            f"{advice(cfg, named.get('name'))}"
        )
    elif not kind and new["open"]:
        lines.append(f"CLEARED {new['open']}")
        new["open"] = None

    if cfg.restart and kind in ("STALL", "OFFLINE") and waited >= cfg.wait_s:
        # Every idle runner that fits a waiting job is not taking it; with none online, every one that fits.
        lines += restarts(cfg, now, new, idle if kind == "STALL" else dark, restart)
    return new, lines


def main():
    env = os.environ
    try:
        cfg = Config.from_env(env)
    except (ValueError, re.error) as e:
        print(f"stall_check: {e}", file=sys.stderr)
        return 2
    token_file = env.get("STALL_TOKEN_FILE") or os.path.join(env.get("CREDENTIALS_DIRECTORY", ""), "gh-token")
    state_file = env["STALL_STATE"]
    log_file = env.get("STALL_LOG")
    with open(token_file, encoding="utf-8") as f:
        token = f.read().strip()
    try:
        with open(state_file, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    now = time.time()
    state, lines = check(cfg, now, state, http_get(env.get("STALL_API", "https://api.github.com"), token))
    stamp = f"{datetime.fromtimestamp(now, timezone.utc):%Y-%m-%dT%H:%M:%SZ}"
    for line in lines:
        print(line, flush=True)
    if log_file:
        with open(log_file, "a", encoding="utf-8") as f:
            for line in lines:
                f.write(f"{stamp} {line}\n")
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(state_file) or ".")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, state_file)
    return 0 if not state.get("fails") else 1


if __name__ == "__main__":
    sys.exit(main())
