#!/usr/bin/env python3
"""Tests for stall_check.py: python3 -I scripts/stall-check/test_stall_check.py. No network, no token."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "stall_check.py")
sys.dont_write_bytecode = True  # no __pycache__ in the checkout
spec = importlib.util.spec_from_file_location("stall", SCRIPT)
stall = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stall)

CFG = stall.Config("example-org", "example-repo", "fast-ci")
T0 = 1_800_000_000
STAMP = "2027-01-15T08:00:00Z"
LABELS = ("self-hosted", "linux", "fast-ci")


def runner(name="runner-a", status="online", busy=False, labels=LABELS):
    return {"name": name, "status": status, "busy": busy, "labels": [{"name": x} for x in labels]}


def job(name="test", run=7, status="queued", labels=LABELS):
    return {"name": name, "run_id": run, "status": status, "labels": list(labels), "created_at": STAMP}


def fake(runners, jobs, cfg=CFG, run_status="queued"):
    def get(path):
        if path == cfg.runners_path():
            return {"runners": runners}
        if path == cfg.runs_path(run_status):
            return {"workflow_runs": [{"id": 7}] if jobs else []}
        if path.startswith(f"/repos/{cfg.full_repo}/actions/runs?"):
            return {"workflow_runs": []}
        if path.startswith(f"/repos/{cfg.full_repo}/actions/runs/7/jobs"):
            return {"jobs": jobs}
        raise AssertionError(path)
    return get


def play(ticks, cfg=CFG):
    """(seconds after T0, get) pairs, one check each. Returns every line, flat, and the last state."""
    state, out = {}, []
    for at, get in ticks:
        state, lines = stall.check(cfg, T0 + at, state, get)
        out += [(at, line) for line in lines]
    return out, state


class Stall(unittest.TestCase):
    def test_idle_with_a_queued_job_says_so_once_after_5_minutes(self):
        get = fake([runner()], [job()])
        out, _ = play([(at, get) for at in range(0, 601, 60)])
        self.assertEqual([at for at, _ in out], [300])
        line = out[0][1]
        self.assertTrue(line.startswith("STALL label=fast-ci job=test run=7 "), line)
        self.assertIn("runner=runner-a idle_s=300", line)
        self.assertIn("restart=sudo systemctl restart actions.runner.example-org.runner-a.service", line)
        self.assertIn("undo=sudo systemctl start actions.runner.example-org.runner-a.service", line)

    def test_the_wait_is_a_setting(self):
        cfg = stall.Config("example-org", "example-repo", "fast-ci", wait_s=120)
        out, _ = play([(at, fake([runner()], [job()], cfg)) for at in range(0, 601, 60)], cfg)
        self.assertEqual([at for at, _ in out], [120])

    def test_a_job_waiting_inside_a_run_that_has_started_counts(self):
        get = fake([runner()], [job()], run_status="in_progress")
        out, _ = play([(at, get) for at in range(0, 301, 60)])
        self.assertEqual([line.split()[0] for _, line in out], ["STALL"])

    def test_repository_runners_and_their_unit_name(self):
        cfg = stall.Config("example-org", "example-repo", "fast-ci", scope="repo",
                           unit="actions.runner.{org}-{repo}.{runner}.service")
        self.assertEqual(cfg.runners_path(), "/repos/example-org/example-repo/actions/runners?per_page=100")
        out, _ = play([(at, fake([runner()], [job()], cfg)) for at in range(0, 301, 60)], cfg)
        self.assertIn("actions.runner.example-org-example-repo.runner-a.service", out[0][1])

    def test_settings_are_checked(self):
        for bad in ({"STALL_ORG": "", "STALL_REPO": "r", "STALL_LABEL": "l"},
                    {"STALL_ORG": "o", "STALL_REPO": "r/../x", "STALL_LABEL": "l"},
                    {"STALL_ORG": "o", "STALL_REPO": "r", "STALL_LABEL": "l", "STALL_RUNNER_SCOPE": "enterprise"}):
            with self.assertRaises(ValueError):
                stall.Config.from_env(bad)

    def test_a_busy_runner_is_never_a_stall(self):
        out, _ = play([(at, fake([runner(busy=True)], [job()])) for at in range(0, 1201, 60)])
        self.assertEqual(out, [])

    def test_a_job_that_waited_behind_others_is_counted_from_the_runner_going_idle(self):
        # Queued for a long time behind busy jobs, then the runner frees up and takes it within a tick or two.
        ticks = [(at, fake([runner(busy=True)], [job()])) for at in range(0, 1201, 60)]
        ticks += [(1260, fake([runner()], [job()])), (1320, fake([runner(busy=True)], [job()]))]
        self.assertEqual(play(ticks)[0], [])

    def test_a_short_idle_gap_says_nothing(self):
        ticks = [(at, fake([runner()], [job()])) for at in range(0, 241, 60)] + [(300, fake([runner()], []))]
        self.assertEqual(play(ticks)[0], [])

    def test_no_queued_job_says_nothing(self):
        self.assertEqual(play([(at, fake([runner()], [])) for at in range(0, 901, 60)])[0], [])

    def test_a_job_for_another_label_is_ignored(self):
        other = job(labels=("self-hosted", "linux"))
        self.assertEqual(play([(at, fake([runner()], [other])) for at in range(0, 901, 60)])[0], [])

    def test_a_new_stall_after_a_clear_says_so_again(self):
        stuck, fine = fake([runner()], [job()]), fake([runner()], [])
        ticks = [(at, stuck) for at in range(0, 301, 60)] + [(360, fine)] + [(at, stuck) for at in range(420, 721, 60)]
        out, _ = play(ticks)
        self.assertEqual([(at, line.split()[0]) for at, line in out], [(300, "STALL"), (360, "CLEARED"), (720, "STALL")])

    def test_offline_with_a_queued_job(self):
        out, _ = play([(at, fake([runner(status="offline")], [job()])) for at in range(0, 301, 60)])
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0][1].startswith("OFFLINE "), out[0][1])
        self.assertIn("offline_s=300", out[0][1])

    def test_the_label_follows_a_move_to_another_runner(self):
        moved = [runner("runner-a", labels=("self-hosted",)), runner("runner-b")]
        out, _ = play([(at, fake(moved, [job()])) for at in range(0, 301, 60)])
        self.assertIn("runner=runner-b", out[0][1])

    def test_the_label_on_no_runner_says_so_at_once(self):
        runners = [runner(labels=("self-hosted",))]
        out, _ = play([(0, fake(runners, [])), (60, fake(runners, []))])
        self.assertEqual([line.split()[0] for _, line in out], ["LABEL"])
        self.assertIn("on no runner", out[0][1])

    def test_several_labelled_runners_are_normal(self):
        three = [runner("runner-a"), runner("runner-b"), runner("runner-c")]
        self.assertEqual(play([(at, fake(three, [])) for at in range(0, 601, 60)])[0], [])

    def test_every_runner_busy_is_never_a_stall(self):
        busy = [runner("runner-a", busy=True), runner("runner-b", busy=True), runner("runner-c", busy=True)]
        self.assertEqual(play([(at, fake(busy, [job()])) for at in range(0, 1201, 60)])[0], [])

    def test_one_idle_runner_among_busy_ones_is_named(self):
        three = [runner("runner-a", busy=True), runner("runner-b"), runner("runner-c", busy=True)]
        out, _ = play([(at, fake(three, [job()])) for at in range(0, 601, 60)])
        self.assertEqual([at for at, _ in out], [300])
        self.assertTrue(out[0][1].startswith("STALL "), out[0][1])
        self.assertIn("runner=runner-b idle_s=300", out[0][1])
        self.assertIn("actions.runner.example-org.runner-b.service", out[0][1])

    def test_one_offline_and_the_rest_busy_is_not_an_alarm(self):
        two = [runner("runner-a", status="offline"), runner("runner-b", busy=True)]
        self.assertEqual(play([(at, fake(two, [job()])) for at in range(0, 1201, 60)])[0], [])

    def test_every_runner_offline_says_offline(self):
        two = [runner("runner-a", status="offline"), runner("runner-b", status="offline")]
        out, _ = play([(at, fake(two, [job()])) for at in range(0, 301, 60)])
        self.assertEqual([line.split()[0] for _, line in out], ["OFFLINE"])

    def test_read_failures_say_so_once_after_three_then_clear(self):
        def broken(_):
            raise stall.ReadFailed("URLError")
        ticks = [(at, broken) for at in range(0, 301, 60)] + [(360, fake([runner()], []))]
        out, state = play(ticks)
        self.assertEqual([(at, line.split()[0]) for at, line in out], [(120, "READ_FAILED"), (360, "CLEARED")])
        self.assertNotIn("fails", state)

    def test_a_read_failure_keeps_the_stall_clock(self):
        def broken(_):
            raise stall.ReadFailed("URLError")
        stuck = fake([runner()], [job()])
        ticks = [(0, stuck), (60, broken), (120, stuck), (300, stuck)]
        self.assertEqual([at for at, _ in play(ticks)[0]], [300])

    def test_a_job_name_cannot_forge_a_line(self):
        out, _ = play([(at, fake([runner()], [job(name="x\nSTALL fake=1 " + "y" * 200)])) for at in range(0, 301, 60)])
        self.assertEqual(len(out), 1)
        self.assertNotIn("\n", out[0][1])
        self.assertIn("job=x_STALL_fake_1_", out[0][1])


ORG = stall.Config("example-org", "", "fast-ci")


def fake_org(runners, jobs_by_repo, repos=None):
    """A fake GitHub for an org-wide check: jobs_by_repo maps a repository to its queued jobs."""
    repos = repos if repos is not None else [{"name": r} for r in jobs_by_repo]
    def get(path):
        if path == ORG.runners_path():
            return {"runners": runners}
        if path == ORG.repos_path():
            return repos
        for name, jobs in jobs_by_repo.items():
            if path == f"/repos/example-org/{name}/actions/runs?status=queued&per_page=100":
                return {"workflow_runs": [{"id": 7}] if jobs else []}
            if path.startswith(f"/repos/example-org/{name}/actions/runs?"):
                return {"workflow_runs": []}
            if path.startswith(f"/repos/example-org/{name}/actions/runs/7/jobs"):
                return {"jobs": jobs}
        raise AssertionError(path)
    return get


class EveryRepository(unittest.TestCase):
    def test_an_empty_repo_watches_every_repository_and_names_the_one_waiting(self):
        get = fake_org([runner()], {"quiet": [], "busy-repo": [job()]})
        out, _ = play([(at, get) for at in range(0, 301, 60)], ORG)
        self.assertEqual([at for at, _ in out], [300])
        self.assertIn(" repo=busy-repo ", out[0][1])

    def test_archived_repositories_are_skipped(self):
        repos = [{"name": "old", "archived": True}, {"name": "live"}]
        get = fake_org([runner()], {"live": []}, repos=repos)
        self.assertEqual(play([(0, get)], ORG)[0], [])

    def test_every_runner_busy_in_one_repository_reads_no_queue(self):
        calls = []
        def get(path):
            calls.append(path)
            return {"runners": [runner(busy=True)]}
        play([(0, get)])
        self.assertEqual(calls, [CFG.runners_path()])

    def test_a_runner_busy_with_no_running_job_is_a_stall_across_the_org(self):
        # GitHub handed the job to a frozen listener: the runner shows busy, the job stays queued.
        get = fake_org([runner("runner-1", busy=True)], {"app": [job()]})
        out, _ = play([(at, get) for at in range(0, 301, 60)], ORG)
        self.assertEqual([at for at, _ in out], [300])
        self.assertIn("runner=runner-1 busy_without_job_s=300", out[0][1])

    def test_a_runner_running_a_job_is_busy_for_real(self):
        running = job(name="build", status="in_progress")
        running["runner_name"] = "runner-1"
        get = fake_org([runner("runner-1", busy=True)], {"app": [job(), running]})
        self.assertEqual(play([(at, get) for at in range(0, 901, 60)], ORG)[0], [])

    def test_the_repo_scope_still_needs_a_repository(self):
        with self.assertRaises(ValueError):
            stall.Config("example-org", "", "fast-ci", scope="repo")


def restarting(**kw):
    return stall.Config("example-org", "example-repo", "fast-ci", unit="ci-runner@{n}.service",
                        restart=True, restart_runners=r"runner-[0-9]+", **kw)


class Restart(unittest.TestCase):
    def play(self, cfg, ticks):
        done, state, out = [], {}, []
        def restart(unit):
            done.append(unit)
            return True, "rc=0"
        for at, get in ticks:
            state, lines = stall.check(cfg, T0 + at, state, get, restart)
            out += [(at, line) for line in lines]
        return out, done

    def test_off_by_default(self):
        self.assertFalse(CFG.restart)
        out, done = self.play(CFG, [(at, fake([runner()], [job()])) for at in range(0, 601, 60)])
        self.assertEqual(done, [])
        self.assertFalse(any(line.startswith("RESTART") for _, line in out))

    def test_a_stalled_runner_is_restarted_once_per_cooldown(self):
        cfg = restarting()
        out, done = self.play(cfg, [(at, fake([runner("runner-3")], [job()], cfg)) for at in range(0, 1201, 60)])
        self.assertEqual(done, ["ci-runner@3.service", "ci-runner@3.service"])
        self.assertEqual([(at, line.split()[0]) for at, line in out],
                         [(300, "STALL"), (300, "RESTART"), (900, "RESTART")])
        self.assertIn("runner=runner-3 unit=ci-runner@3.service rc=0", out[1][1])

    def test_only_idle_runners_are_restarted(self):
        cfg = restarting()
        runners = [runner("runner-1", busy=True), runner("runner-2")]
        _, done = self.play(cfg, [(at, fake(runners, [job()], cfg)) for at in range(0, 301, 60)])
        self.assertEqual(done, ["ci-runner@2.service"])

    def test_a_runner_outside_the_pattern_is_never_restarted(self):
        cfg = restarting()
        runners = [runner("someone-else-1"), runner("runner-1x")]
        out, done = self.play(cfg, [(at, fake(runners, [job()], cfg)) for at in range(0, 601, 60)])
        self.assertEqual(done, [])
        self.assertEqual([line.split()[0] for _, line in out], ["STALL"])

    def test_offline_runners_are_restarted_too(self):
        cfg = restarting()
        runners = [runner("runner-1", status="offline"), runner("runner-2", status="offline")]
        _, done = self.play(cfg, [(at, fake(runners, [job()], cfg)) for at in range(0, 301, 60)])
        self.assertEqual(done, ["ci-runner@1.service", "ci-runner@2.service"])

    def test_a_failed_restart_says_so(self):
        cfg = restarting()
        state, lines = {}, []
        for at in range(0, 301, 60):
            state, lines = stall.check(cfg, T0 + at, state, fake([runner("runner-1")], [job()], cfg),
                                       lambda unit: (False, "rc=5"))
        self.assertEqual(lines[-1], "RESTART_FAILED runner=runner-1 unit=ci-runner@1.service rc=5")

    def test_a_job_pinned_to_one_runner_only_counts_that_runner(self):
        cfg = restarting()
        pinned = job(labels=("self-hosted", "fast-ci", "only-2"))
        busy_two = [runner("runner-1"), runner("runner-2", busy=True, labels=LABELS + ("only-2",))]
        out, done = self.play(cfg, [(at, fake(busy_two, [pinned], cfg)) for at in range(0, 601, 60)])
        self.assertEqual((out, done), ([], []))
        idle_two = [runner("runner-1"), runner("runner-2", labels=LABELS + ("Only-2",))]
        out, done = self.play(cfg, [(at, fake(idle_two, [pinned], cfg)) for at in range(0, 301, 60)])
        self.assertEqual(done, ["ci-runner@2.service"])
        self.assertIn("runner=runner-2 idle_s=300", out[0][1])

    def test_idle_then_offline_keeps_one_clock(self):
        cfg = restarting()
        ticks = [(at, fake([runner("runner-4")], [job()], cfg)) for at in (0, 60)]
        ticks += [(at, fake([runner("runner-4", status="offline")], [job()], cfg)) for at in range(120, 301, 60)]
        out, done = self.play(cfg, ticks)
        self.assertEqual([(at, line.split()[0]) for at, line in out], [(300, "OFFLINE"), (300, "RESTART")])
        self.assertEqual(done, ["ci-runner@4.service"])

    def test_restart_needs_a_runner_pattern(self):
        with self.assertRaises(ValueError):
            stall.Config.from_env({"STALL_ORG": "o", "STALL_REPO": "r", "STALL_LABEL": "l", "STALL_RESTART": "1"})

    def test_the_real_restart_refuses_an_odd_unit_name(self):
        self.assertEqual(stall.systemctl_restart("x; reboot"), (False, "bad_unit_name"))


class Handler(BaseHTTPRequestHandler):
    seen = []
    token_seen = []
    status = 200

    def do_GET(self):
        Handler.seen.append(("GET", self.path))
        Handler.token_seen.append(self.headers.get("Authorization"))
        if Handler.status != 200:
            self.send_error(Handler.status)
            return
        if self.path == CFG.runners_path():
            body = {"runners": [runner()]}
        elif self.path.startswith(f"/repos/{CFG.full_repo}/actions/runs?"):
            body = {"workflow_runs": []}
        else:
            self.send_error(404)
            return
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _refuse(self):
        Handler.seen.append((self.command, self.path))
        self.send_error(405)

    do_POST = do_PUT = do_PATCH = do_DELETE = _refuse

    def log_message(self, *args):
        pass


class Whole(unittest.TestCase):
    """The script as the timer runs it, against a local stub of GitHub."""

    def setUp(self):
        Handler.seen, Handler.token_seen, Handler.status = [], [], 200
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.dir = tempfile.TemporaryDirectory()
        token = os.path.join(self.dir.name, "gh-token")
        with open(token, "w", encoding="utf-8") as f:
            f.write("SECRET-TOKEN\n")
        self.env = {
            "PATH": os.environ["PATH"],
            "STALL_ORG": CFG.org,
            "STALL_REPO": CFG.repo,
            "STALL_LABEL": CFG.label,
            "STALL_TOKEN_FILE": token,
            "STALL_STATE": os.path.join(self.dir.name, "state.json"),
            "STALL_LOG": os.path.join(self.dir.name, "stall.log"),
            "STALL_API": f"http://127.0.0.1:{self.server.server_address[1]}",
        }

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.dir.cleanup()

    def run_it(self):
        return subprocess.run([sys.executable, "-I", SCRIPT], env=self.env, capture_output=True, text=True, timeout=60)

    def test_it_only_ever_gets_and_sends_the_token_only_in_its_header(self):
        done = self.run_it()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual({m for m, _ in Handler.seen}, {"GET"})
        self.assertEqual(set(Handler.token_seen), {"Bearer SECRET-TOKEN"})
        self.assertTrue(all("SECRET" not in p for _, p in Handler.seen))
        self.assertNotIn("SECRET", done.stdout + done.stderr)

    def test_a_refused_read_keeps_the_token_out_of_every_output_and_exits_1(self):
        Handler.status = 403
        for _ in range(3):
            done = self.run_it()
            self.assertEqual(done.returncode, 1)
            self.assertNotIn("SECRET", done.stdout + done.stderr)
        with open(self.env["STALL_LOG"], encoding="utf-8") as f:
            log = f.read()
        self.assertEqual(log.count("READ_FAILED"), 1, log)
        self.assertNotIn("SECRET", log)

    def test_missing_settings_exit_2_without_reading(self):
        del self.env["STALL_LABEL"]
        done = self.run_it()
        self.assertEqual(done.returncode, 2)
        self.assertEqual(Handler.seen, [])


if __name__ == "__main__":
    unittest.main()
