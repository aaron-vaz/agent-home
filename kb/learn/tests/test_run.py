"""Tests for kb-learn run: the unattended engine. Run: python3 -I kb/learn/tests/test_run.py

Everything runs in a fake HOME with a temp state dir, KB and token. The clock is injected through
KB_LEARN_NOW (honoured only with KB_LEARN_TEST=1) and file mtimes. No test calls the network or the
real claude: the runner is a fake, and the default runner is checked against a fake claude script on PATH.
"""
from __future__ import annotations

import fcntl
import gc
import json
import os
import re
import signal
import stat
import subprocess
import sys
import shutil
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
LEARN = os.path.dirname(HERE)
sys.path.insert(0, LEARN)
sys.path.insert(0, HERE)

import cli  # noqa: E402
import notify  # noqa: E402
import review  # noqa: E402
import run  # noqa: E402
import judge  # noqa: E402
from test_judge import keep, drop  # noqa: E402
from test_review import (  # noqa: E402
    QUOTE_ONE, QUOTE_TWO, QUOTE_THREE, FakeRunner, ReviewCase, proposal, session_records, write_jsonl)

NOW = "2026-03-10T12:00:00Z"
NOW_TS = run.parse_iso(NOW)
TOKEN = "fake-token-value-xyz"
HOUR = 3600
LINE_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ [a-z-]+ \S+( [a-z_]+=[A-Za-z0-9_.:-]+)*$")


def session_id(n):
    return "%08x-0000-4000-8000-%012x" % (0x10000000 + n, n)


class RunCase(ReviewCase):
    # The judge is off unless a test class turns it on, so the reviewer-only tests keep their call counts.
    JUDGE = False

    def setUp(self):
        super().setUp()
        if not self.JUDGE:
            self.write_config("{}")
        patcher = mock.patch.dict(os.environ, {"KB_LEARN_TEST": "1", "KB_LEARN_NOW": NOW})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(review.CHILD_ENV, None)
        # No test here may reach a real notification channel: the recorder stands in for notify.send.
        self.notified = []

        self.notify_events = []

        def record_send(code, message, log=None, days=None):
            self.notify_events.append((code, days))
            self.notified.append(message)
            return {"macos": "skipped", "linux": "skipped", "ha": "skipped"}

        patcher = mock.patch.object(notify, "send", record_send)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.write_token()
        # An unclosed connection from an earlier test must not warn into a captured stderr here.
        gc.collect()

    def write_token(self, text=TOKEN + "\n"):
        os.makedirs(self.config_dir, exist_ok=True)
        path = os.path.join(self.config_dir, "claude-token")
        with open(path, "w") as fh:
            fh.write(text)
        os.chmod(path, 0o600)
        return path

    def add_session(self, number, age_minutes=120, humans=4):
        texts = ["please " + QUOTE_ONE + ", tag%d" % number, "no, " + QUOTE_TWO + " because they add noise",
                 "also " + QUOTE_THREE + " since the tool rewrites it", "thanks, that works now"][:humans]
        path = os.path.join(self.projects, "p%d" % number, "s%d.jsonl" % number)
        write_jsonl(path, session_records(texts, session=session_id(number)))
        stamp = NOW_TS - age_minutes * 60
        os.utime(path, (stamp, stamp))
        return session_id(number)

    def write_config(self, text):
        path = os.path.join(self.home, ".config", "agent-home", "learn.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            data = json.loads(text, object_pairs_hook=cli._pairs)
        except ValueError:
            data = None
        if isinstance(data, dict) and "judge_enabled" not in data and not self.JUDGE:
            data["judge_enabled"] = False
            text = json.dumps(data)
        with open(path, "w") as fh:
            fh.write(text)

    def make_state_dir(self):
        os.makedirs(self.state, 0o700, exist_ok=True)

    def write_run_state(self, **changes):
        self.make_state_dir()
        data = run.blank_state()
        data.update(changes)
        run.save_run_state(self.state, data)

    def run_state(self):
        return run.load_run_state(self.state)

    def run_cmd(self, *argv, runner=None):
        runner = runner if runner is not None else FakeRunner([])
        code, out, errout = self.cli("run", *argv, runner=runner)
        return runner, code, out, errout

    def log_lines(self):
        path = os.path.join(self.state, "run.log")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as fh:
            return fh.read().splitlines()

    def state_snapshot(self):
        found = {}
        for base, _, names in os.walk(self.state):
            for name in names:
                path = os.path.join(base, name)
                with open(path, "rb") as fh:
                    found[os.path.relpath(path, self.state)] = fh.read()
        return found


class DueGuardTest(RunCase):
    def test_not_due_is_silent_and_touches_nothing(self):
        self.add_session(1)
        self.write_run_state(last_run_started=run.iso(NOW_TS - 1 * HOUR), last_run_result="ok")
        before = self.state_snapshot()
        runner, code, out, errout = self.run_cmd("--if-due")
        self.assertEqual((code, out, errout), (0, "", ""))
        self.assertEqual(runner.calls, [])
        self.assertFalse(os.path.exists(os.path.join(self.state, "index.db")))
        self.assertEqual(self.state_snapshot(), before)

    def test_due_after_the_interval(self):
        self.add_session(1)
        self.write_run_state(last_run_started=run.iso(NOW_TS - 6 * HOUR + 60))
        runner, code, _, _ = self.run_cmd("--if-due")
        self.assertEqual((code, len(runner.calls)), (0, 0))
        self.write_run_state(last_run_started=run.iso(NOW_TS - 6 * HOUR - 60))
        runner, code, _, _ = self.run_cmd("--if-due")
        self.assertEqual((code, len(runner.calls)), (0, 1))
        self.assertEqual(self.run_state()["last_run_started"], NOW)

    def test_the_interval_comes_from_the_config(self):
        self.add_session(1)
        self.write_config('{"run_interval_hours": 1}')
        self.write_run_state(last_run_started=run.iso(NOW_TS - 2 * HOUR))
        runner, code, _, _ = self.run_cmd("--if-due")
        self.assertEqual(len(runner.calls), 1)

    def test_a_failure_backoff_window_keeps_it_quiet(self):
        self.add_session(1)
        cases = ((1, 11, 0), (1, 13, 1), (2, 23, 0), (2, 25, 1), (6, 25, 1))
        for failures, hours_ago, calls in cases:
            with self.subTest(failures=failures, hours_ago=hours_ago):
                self.write_run_state(last_run_started=run.iso(NOW_TS - hours_ago * HOUR), consecutive_failures=failures)
                if os.path.exists(os.path.join(self.state, "reviewed.json")):
                    os.remove(os.path.join(self.state, "reviewed.json"))
                runner, code, out, _ = self.run_cmd("--if-due")
                self.assertEqual((code, out, len(runner.calls)), (0, "", calls))

    def test_without_if_due_the_interval_and_backoff_are_ignored(self):
        self.add_session(1)
        self.write_run_state(last_run_started=run.iso(NOW_TS - 60), consecutive_failures=3)
        runner, code, _, _ = self.run_cmd()
        self.assertEqual((code, len(runner.calls)), (0, 1))

    def test_the_test_clock_is_ignored_without_the_test_flag(self):
        with mock.patch.dict(os.environ, {"KB_LEARN_NOW": "2001-01-01T00:00:00Z"}):
            os.environ.pop("KB_LEARN_TEST")
            self.assertLess(abs(run.clock() - time.time()), 5)
        with mock.patch.dict(os.environ, {"KB_LEARN_TEST": "1", "KB_LEARN_NOW": "2001-01-01T00:00:00Z"}):
            self.assertEqual(run.clock(), run.parse_iso("2001-01-01T00:00:00Z"))

    def test_a_run_that_starts_records_the_start_even_with_nothing_to_review(self):
        runner, code, out, errout = self.run_cmd("--if-due")
        self.assertEqual((code, out, errout, runner.calls), (0, "", "", []))
        state = self.run_state()
        self.assertEqual((state["last_run_started"], state["last_run_result"]), (NOW, "ok"))


class ClockSkewTest(RunCase):
    def test_a_last_start_far_in_the_future_counts_as_due_and_is_logged(self):
        self.add_session(1)
        self.write_run_state(last_run_started=run.iso(NOW_TS + 2 * HOUR), last_run_result="ok")
        runner, code, out, errout = self.run_cmd("--if-due")
        self.assertEqual((code, out, errout), (0, "", ""))
        self.assertEqual(len(runner.calls), 1)
        self.assertTrue(any(" clock-skew " in line for line in self.log_lines()))
        self.assertEqual(self.run_state()["last_run_started"], NOW)

    def test_a_last_start_within_the_slack_is_not_skew(self):
        self.add_session(1)
        self.write_run_state(last_run_started=run.iso(NOW_TS + 30 * 60), last_run_result="ok")
        runner, code, out, errout = self.run_cmd("--if-due")
        self.assertEqual((code, out, errout, runner.calls), (0, "", "", []))
        self.assertEqual(self.log_lines(), [])

    def test_status_shows_a_skewed_start_as_due(self):
        self.write_run_state(last_run_started=run.iso(NOW_TS + 48 * HOUR), last_run_result="ok")
        code, out, _ = self.cli("status")
        self.assertIn("next_due: now", out)

    def test_the_auth_marker_still_wins_over_skew(self):
        due = run.decide_due(dict(run.blank_state(), last_run_started=run.iso(NOW_TS + 48 * HOUR),
                                  auth_failed={"token_mtime_ns": 5, "at": ""}),
                             {"run_interval_hours": 6}, NOW_TS, 5, True)
        self.assertEqual(due[:2], (False, "auth-failed"))


class MutationGapTest(RunCase):
    """Each test here fails when one specific line of run.py is removed (see kb/learn/AGENTS.md)."""

    def test_the_due_guard_is_checked_again_under_the_lock(self):
        self.add_session(1)
        self.write_run_state(last_run_started=run.iso(NOW_TS - 7 * HOUR), last_run_result="ok")
        real = run.take_lock
        racer = []

        def take_lock_after_a_rival_run(state):
            fd = real(state)
            # The rival run finished between the cheap check and this lock.
            self.write_run_state(last_run_started=NOW, last_run_finished=NOW, last_run_result="ok")
            racer.append(fd)
            return fd

        runner = FakeRunner([])
        with mock.patch.object(run, "take_lock", take_lock_after_a_rival_run):
            code, out, errout = self.cli("run", "--if-due", runner=runner)
        self.assertEqual((code, out, errout), (0, "", ""))
        self.assertEqual(runner.calls, [])
        self.assertEqual(len(racer), 1)
        self.assertEqual(self.reviewed() if os.path.exists(os.path.join(self.state, "reviewed.json")) else {}, {})

    def test_run_state_is_saved_after_a_session_that_succeeds(self):
        first = self.add_session(1, age_minutes=200)
        self.add_session(2, age_minutes=100)
        self.write_run_state(sessions={first: {"count": 1, "reason": "earlier failure", "failed_permanently": False}})

        class KillOnSecond(FakeRunner):
            def __call__(inner, *args):
                if inner.calls:
                    raise RuntimeError("killed between sessions")
                return FakeRunner.__call__(inner, *args)

        with self.assertRaises(RuntimeError):
            self.cli("run", runner=KillOnSecond([]))
        self.assertIn(first, self.reviewed())
        self.assertEqual(self.run_state()["sessions"], {})

    def test_run_state_is_saved_after_a_session_that_fails(self):
        first = self.add_session(1, age_minutes=200)
        self.add_session(2, age_minutes=100)

        class SchemaThenKill(FakeRunner):
            def __call__(inner, *args):
                inner.calls.append({})
                if len(inner.calls) == 1:
                    return "not json at all"
                raise RuntimeError("killed after the failure")

        with self.assertRaises(RuntimeError):
            self.cli("run", runner=SchemaThenKill([]))
        entry = self.run_state()["sessions"][first]
        self.assertEqual((entry["count"], entry["failed_permanently"]), (1, False))


class SignalTest(RunCase):
    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.pidfile = os.path.join(self.tmp, "claude.pid")
        script = os.path.join(self.bin, "claude")
        with open(script, "w") as fh:
            fh.write("#!/bin/sh\ncat > /dev/null\necho $$ > '%s.tmp'\nmv '%s.tmp' '%s'\nexec sleep 60\n"
                     % (self.pidfile, self.pidfile, self.pidfile))
        os.chmod(script, 0o755)

    def start_run(self, ignore_hup=False):
        env = dict(os.environ)
        env["PATH"] = self.bin + os.pathsep + "/usr/bin" + os.pathsep + "/bin"
        # An ignore survives exec: this is what the session-start poke's trap leaves behind.
        preexec = (lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN)) if ignore_hup else None
        proc = subprocess.Popen([sys.executable, "-I", os.path.join(LEARN, "cli.py"), "run"], env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                preexec_fn=preexec)
        self.addCleanup(self.reap, proc)
        return proc

    def reap(self, proc):
        if proc.poll() is None:
            proc.kill()
        proc.communicate()

    def kill_child_group(self, pgid):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            pass

    def wait_for_child(self, proc):
        deadline = time.time() + 30
        while time.time() < deadline:
            if os.path.exists(self.pidfile):
                with open(self.pidfile) as fh:
                    text = fh.read().strip()
                if text:
                    self.addCleanup(self.kill_child_group, int(text))
                    return int(text)
            self.assertIsNone(proc.poll(), "the run ended before the fake claude started")
            time.sleep(0.05)
        self.fail("the fake claude did not start")

    def alive(self, pgid):
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return False
        return True

    def test_sigterm_and_sighup_kill_the_claude_child_and_record_interrupted(self):
        for signum in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=signum.name):
                if os.path.exists(self.pidfile):
                    os.remove(self.pidfile)
                self.add_session(1)
                self.write_run_state()
                proc = self.start_run()
                child = self.wait_for_child(proc)
                self.assertTrue(self.alive(child))
                proc.send_signal(signum)
                proc.communicate(timeout=30)
                self.assertEqual(proc.returncode, 128 + signum)
                deadline = time.time() + 10
                while self.alive(child) and time.time() < deadline:
                    time.sleep(0.05)
                self.assertFalse(self.alive(child), "the claude child survived")
                state = self.run_state()
                self.assertEqual(state["last_run_result"], "interrupted")
                self.assertNotEqual(state["last_run_finished"], "")
                self.assertTrue(any(" run-interrupted " in line for line in self.log_lines()))
                fd = os.open(os.path.join(self.state, ".run.lock"), os.O_RDWR)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally:
                    os.close(fd)

    def test_an_inherited_sighup_ignore_is_kept_and_the_run_goes_on(self):
        self.add_session(1)
        self.write_run_state()
        proc = self.start_run(ignore_hup=True)
        child = self.wait_for_child(proc)
        proc.send_signal(signal.SIGHUP)
        time.sleep(1.0)
        self.assertIsNone(proc.poll(), "an ignored SIGHUP stopped the run")
        self.assertTrue(self.alive(child))
        self.assertNotEqual(self.run_state()["last_run_result"], "interrupted")
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 128 + signal.SIGTERM)

    def test_the_handlers_leave_an_ignored_sighup_alone(self):
        before = signal.signal(signal.SIGHUP, signal.SIG_IGN)
        self.addCleanup(signal.signal, signal.SIGHUP, before)
        restore = run._install_signal_handlers()
        self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
        self.assertEqual(signal.getsignal(signal.SIGTERM), run._raise_interrupted)
        restore()
        self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)

    def test_the_old_handlers_come_back_after_a_run(self):
        self.add_session(1)
        before = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP))
        self.cli("run", runner=FakeRunner([]))
        self.assertEqual((signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP)), before)


class LockAndGuardTest(RunCase):
    def hold_lock(self):
        self.make_state_dir()
        fd = os.open(os.path.join(self.state, ".run.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.addCleanup(os.close, fd)

    def test_a_held_lock_is_silent_under_if_due_and_exit_2_otherwise(self):
        self.add_session(1)
        self.hold_lock()
        runner, code, out, errout = self.run_cmd("--if-due")
        self.assertEqual((code, out, errout, runner.calls), (0, "", "", []))
        runner, code, out, errout = self.run_cmd()
        self.assertEqual(code, 2)
        self.assertIn("another run is active", errout)
        self.assertEqual(runner.calls, [])
        self.assertFalse(os.path.exists(os.path.join(self.state, "run-state.json")))

    def test_the_lock_file_is_private(self):
        self.run_cmd()
        mode = stat.S_IMODE(os.stat(os.path.join(self.state, ".run.lock")).st_mode)
        self.assertEqual(mode, 0o600)

    def test_the_lock_is_released_after_a_run(self):
        self.run_cmd()
        fd = os.open(os.path.join(self.state, ".run.lock"), os.O_RDWR)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_the_recursion_guard_refuses_run_and_propose(self):
        self.add_session(1)
        with mock.patch.dict(os.environ, {review.CHILD_ENV: "1"}):
            runner, code, out, errout = self.run_cmd("--if-due")
            self.assertEqual((code, out, errout, runner.calls), (0, "", "", []))
            runner, code, out, errout = self.run_cmd()
            self.assertEqual(code, 2)
            self.assertIn("reviewer child", errout)
            self.assertEqual(runner.calls, [])
            runner = FakeRunner([])
            code, out, errout = self.cli("propose", session_id(1)[:8], runner=runner)
            self.assertEqual(code, 2)
            self.assertIn("reviewer child", errout)
            self.assertEqual(runner.calls, [])
        self.assertFalse(os.path.exists(self.state))

    def test_the_recursion_guard_holds_even_when_the_variable_is_empty(self):
        with mock.patch.dict(os.environ, {review.CHILD_ENV: ""}):
            runner, code, out, errout = self.run_cmd("--if-due")
        self.assertEqual((code, out, errout, runner.calls), (0, "", "", []))
        self.assertFalse(os.path.exists(self.state))


class SequenceTest(RunCase):
    def test_quiet_sessions_only(self):
        busy = self.add_session(1, age_minutes=10)
        quiet = self.add_session(2, age_minutes=120)
        runner, code, _, errout = self.run_cmd()
        self.assertEqual(code, 0, errout)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(list(self.reviewed()), [quiet])
        self.assertNotIn(busy, self.reviewed())

    def test_the_quiet_window_comes_from_the_config(self):
        self.add_session(1, age_minutes=10)
        self.write_config('{"run_quiet_minutes": 5}')
        runner, code, _, _ = self.run_cmd()
        self.assertEqual(len(runner.calls), 1)

    def test_a_session_just_inside_the_window_waits(self):
        self.add_session(1, age_minutes=29)
        runner, code, _, _ = self.run_cmd()
        self.assertEqual(runner.calls, [])
        self.add_session(2, age_minutes=31)
        runner, code, _, _ = self.run_cmd()
        self.assertEqual(len(runner.calls), 1)

    def test_oldest_first_and_at_most_max_sessions(self):
        for number, age in ((1, 300), (2, 900), (3, 600), (4, 1200)):
            self.add_session(number, age_minutes=age)
        runner, code, _, errout = self.run_cmd("--max-sessions", "2")
        self.assertEqual(code, 0, errout)
        self.assertEqual(len(runner.calls), 2)
        self.assertIn("tag4", runner.calls[0]["input"])
        self.assertIn("tag2", runner.calls[1]["input"])
        self.assertEqual(sorted(self.reviewed()), sorted([session_id(4), session_id(2)]))

    def test_run_max_sessions_comes_from_the_config(self):
        for number in (1, 2, 3):
            self.add_session(number, age_minutes=100 * number)
        self.write_config('{"run_max_sessions": 1}')
        runner, _, _, _ = self.run_cmd()
        self.assertEqual(len(runner.calls), 1)

    def test_default_is_five_sessions(self):
        for number in range(1, 8):
            self.add_session(number, age_minutes=100 * number)
        runner, _, _, _ = self.run_cmd()
        self.assertEqual(len(runner.calls), 5)

    def test_reviewed_sessions_are_not_sent_again_and_nothing_is_accepted(self):
        self.add_session(1)
        runner, code, out, _ = self.run_cmd("--json")
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(json.loads(out)["status"], "ok")
        runner, _, _, _ = self.run_cmd()
        self.assertEqual(runner.calls, [])
        self.assertFalse(os.path.exists(os.path.join(self.state, "decisions.json")))

    def test_staged_proposals_never_reach_the_kb(self):
        self.add_session(1)
        runner, code, out, _ = self.run_cmd(runner=FakeRunner([proposal()]))
        self.assertEqual(code, 0)
        self.assertEqual(len(self.staged()), 1)
        for base, _, names in os.walk(self.kb):
            self.assertEqual([n for n in names if n.endswith(".md")], [], base)
        self.assertFalse(os.path.exists(os.path.join(self.state, "decisions.json")))

    def test_few_human_turns_are_not_candidates_and_cost_nothing(self):
        self.add_session(1, humans=2)
        runner, code, _, _ = self.run_cmd()
        self.assertEqual((code, runner.calls), (0, []))

    def test_a_skipped_session_is_checked_again(self):
        sid = self.add_session(1, humans=4)
        self.make_state_dir()
        review.save_reviewed(self.state, {sid: {"reviewed_at": NOW, "skipped": "min_human_turns", "input_hash": "",
                                                "proposals": 0, "dropped": 0}})
        runner, code, _, _ = self.run_cmd()
        self.assertEqual(len(runner.calls), 1)
        self.assertNotIn("skipped", self.reviewed()[sid])

    def test_the_summary_line_prints_only_when_something_was_proposed(self):
        self.add_session(1)
        runner, code, out, errout = self.run_cmd(runner=FakeRunner([]))
        self.assertEqual((code, out, errout), (0, "", ""))
        self.add_session(2)
        runner, code, out, errout = self.run_cmd(runner=FakeRunner([proposal()]))
        self.assertEqual(out, "kb-learn: 1 proposals from 1 sessions (kb-learn review list)\n")
        self.assertEqual(errout, "")

    def test_json_output(self):
        self.add_session(1)
        runner, code, out, _ = self.run_cmd("--json", runner=FakeRunner([proposal()]))
        data = json.loads(out)
        self.assertEqual((data["status"], data["sessions"], data["proposals"], data["calls"]), ("ok", 1, 1, 1))
        self.assertEqual(data["worst_case_usd"], 0.5)

    def test_unreadable_transcripts_do_not_stop_the_run(self):
        self.add_session(1)
        odd = os.path.join(self.projects, "pz", "odd.jsonl")
        os.makedirs(os.path.dirname(odd))
        with open(odd, "w") as fh:
            for _ in range(120):
                fh.write(json.dumps({"kind": "other", "payload": "y" * 60}) + "\n")
        runner, code, _, errout = self.run_cmd()
        self.assertEqual((code, len(runner.calls)), (0, 1), errout)


class LimitTest(RunCase):
    def timed_runner(self, seconds):
        clock = [NOW_TS]

        class Runner(FakeRunner):
            def __call__(inner, *args):
                clock[0] += seconds
                return FakeRunner.__call__(inner, *args)

        return Runner([]), mock.patch.object(run, "clock", lambda: clock[0])

    def test_the_time_cap_stops_before_the_next_session(self):
        for number in (1, 2, 3):
            self.add_session(number, age_minutes=100 * number)
        self.write_config('{"run_max_minutes": 1}')
        runner, patched = self.timed_runner(400)
        with patched:
            code, out, errout = self.cli("run", "--json", runner=runner)
        self.assertEqual(code, 0, errout)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(json.loads(out)["status"], "time-cap")
        self.assertEqual(self.run_state()["last_run_result"], "time-cap")
        self.assertEqual(list(self.reviewed()), [session_id(3)])

    def test_the_spend_cap_stops_before_the_next_session(self):
        for number in (1, 2, 3):
            self.add_session(number, age_minutes=100 * number)
        self.write_config('{"run_max_usd": 0.5}')
        runner, code, out, _ = self.run_cmd("--json")
        self.assertEqual(len(runner.calls), 1)
        data = json.loads(out)
        self.assertEqual((data["status"], data["calls"], data["worst_case_usd"]), ("spend-cap", 1, 0.5))

    def test_the_spend_cap_allows_exactly_the_calls_that_fit(self):
        for number in (1, 2, 3, 4):
            self.add_session(number, age_minutes=100 * number)
        self.write_config('{"run_max_usd": 1.5}')
        runner, code, out, _ = self.run_cmd("--json")
        self.assertEqual(len(runner.calls), 3)
        self.assertEqual(json.loads(out)["worst_case_usd"], 1.5)

    def test_the_default_spend_cap_is_two_fifty_and_fits_the_default_session_limit(self):
        for number in range(1, 7):
            self.add_session(number, age_minutes=100 * number)
        self.write_config('{"run_max_sessions": 6}')
        runner, _, _, _ = self.run_cmd()
        self.assertEqual(len(runner.calls), 5)
        self.assertEqual(run.RUN_LIMITS["run_max_usd"][0], 2.5)
        self.assertEqual(run.max_calls({"run_max_usd": run.RUN_LIMITS["run_max_usd"][0]}),
                         run.RUN_LIMITS["run_max_sessions"][0])

    def test_state_is_saved_after_each_session(self):
        for number in (1, 2):
            self.add_session(number, age_minutes=100 * number)

        class Boom(FakeRunner):
            def __call__(inner, *args):
                if inner.calls:
                    raise RuntimeError("killed between sessions")
                return FakeRunner.__call__(inner, *args)

        runner = Boom([proposal()])
        with self.assertRaises(RuntimeError):
            self.cli("run", runner=runner)
        self.assertEqual(list(self.reviewed()), [session_id(2)])
        self.assertEqual(len(self.staged()), 1)
        state = self.run_state()
        self.assertEqual((state["last_run_started"], state["last_run_result"]), (NOW, "running"))
        fd = os.open(os.path.join(self.state, ".run.lock"), os.O_RDWR)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


class FailureTest(RunCase):
    def test_schema_failures_continue_then_give_up_after_three(self):
        bad = self.add_session(1, age_minutes=300)
        good = self.add_session(2, age_minutes=200)
        outputs = {"tag1": "not json at all"}

        class Picky(FakeRunner):
            def __call__(inner, system, text, model, budget):
                inner.calls.append({"input": text})
                return "not json at all" if "tag1" in text else "[]"

        for attempt in (1, 2, 3):
            runner = Picky([])
            code, out, errout = self.cli("run", runner=runner)
            self.assertEqual((code, errout), (0, ""))
            entry = self.run_state()["sessions"][bad]
            self.assertEqual(entry["count"], attempt)
            self.assertEqual(entry["failed_permanently"], attempt == 3)
            self.assertNotIn(bad, self.reviewed())
        self.assertIn(good, self.reviewed())
        self.assertEqual(self.run_state()["consecutive_failures"], 0)
        runner = Picky([])
        self.cli("run", runner=runner)
        self.assertEqual(runner.calls, [])

    def test_the_failure_keeps_going_with_the_next_session_in_the_same_run(self):
        self.add_session(1, age_minutes=300)
        self.add_session(2, age_minutes=200)

        class Picky(FakeRunner):
            def __call__(inner, system, text, model, budget):
                inner.calls.append({"input": text})
                return "not json at all" if "tag1" in text else "[]"

        runner = Picky([])
        code, out, _ = self.cli("run", "--json", runner=runner)
        self.assertEqual(len(runner.calls), 2)
        self.assertEqual(json.loads(out)["failed"], 1)

    def test_failed_permanently_shows_in_status_and_a_forced_propose_clears_it(self):
        sid = self.add_session(1)
        self.write_run_state(sessions={sid: {"count": 3, "reason": "output is not a JSON array",
                                              "failed_permanently": True}})
        code, out, _ = self.cli("status")
        self.assertIn("failed_permanently: 1\n", out)
        self.assertIn("failed_permanently_session: %s (output is not a JSON array)" % sid[:8], out)
        runner, code, _, _ = self.run_cmd()
        self.assertEqual(runner.calls, [])
        code, out, errout = self.cli("propose", sid[:8], "--force", runner=FakeRunner([]))
        self.assertEqual(code, 0, errout)
        code, out, _ = self.cli("status")
        self.assertIn("failed_permanently: 0\n", out)

    def test_two_runner_failures_in_a_row_stop_the_run_and_count(self):
        first = self.add_session(1, age_minutes=300)
        second = self.add_session(2, age_minutes=200)
        self.add_session(3, age_minutes=100)
        runner = FakeRunner(review.RunnerError("claude timed out"))
        code, out, errout = self.cli("run", "--if-due", runner=runner)
        self.assertEqual((code, out, errout), (0, "", ""))
        self.assertEqual(len(runner.calls), 2)
        state = self.run_state()
        self.assertEqual((state["consecutive_failures"], state["last_run_result"]), (1, "failed"))
        self.assertEqual((state["sessions"][first]["count"], state["sessions"][second]["count"]), (1, 1))
        self.assertTrue(any(" run-failed " in line for line in self.log_lines()))
        runner = FakeRunner(review.RunnerError("claude timed out"))
        code, out, errout = self.cli("run", runner=runner)
        self.assertEqual(code, 2)
        self.assertIn("claude timed out", errout)
        self.assertEqual(self.run_state()["consecutive_failures"], 2)

    def runner_failing_for(self, *tags, outcome="[]"):
        class Picky(FakeRunner):
            def __call__(inner, system, text, model, budget):
                inner.calls.append({"input": text})
                if any(tag in text for tag in tags):
                    raise review.RunnerError("claude timed out")
                return outcome

        return Picky([])

    def test_a_poison_session_at_the_head_is_retired_after_three_runs_and_does_not_stall_the_queue(self):
        poison = self.add_session(1, age_minutes=300)
        other = self.add_session(2, age_minutes=200)
        runner = self.runner_failing_for("tag1")
        code, out, errout = self.cli("run", "--json", runner=runner)
        self.assertEqual(code, 0, errout)
        self.assertEqual(len(runner.calls), 2)
        self.assertEqual(list(self.reviewed()), [other])
        state = self.run_state()
        self.assertEqual((state["sessions"][poison]["count"], state["consecutive_failures"]), (1, 0))
        self.assertEqual(json.loads(out)["failed"], 1)
        for attempt in (2, 3):
            self.cli("run", runner=self.runner_failing_for("tag1"))
            self.assertEqual(self.run_state()["sessions"][poison]["count"], attempt)
        self.assertTrue(self.run_state()["sessions"][poison]["failed_permanently"])
        runner = self.runner_failing_for("tag1")
        self.cli("run", runner=runner)
        self.assertEqual(runner.calls, [])

    def test_a_single_runner_failure_followed_by_a_success_resets_the_in_run_streak(self):
        self.add_session(1, age_minutes=500)
        self.add_session(2, age_minutes=400)
        self.add_session(3, age_minutes=300)
        self.add_session(4, age_minutes=200)
        runner = self.runner_failing_for("tag1", "tag3")
        code, out, errout = self.cli("run", "--json", runner=runner)
        self.assertEqual(code, 0, errout)
        self.assertEqual(len(runner.calls), 4)
        data = json.loads(out)
        self.assertEqual((data["status"], data["failed"]), ("ok", 2))
        self.assertEqual(self.run_state()["consecutive_failures"], 0)

    def test_a_schema_failure_between_two_runner_failures_resets_the_streak(self):
        for number in (1, 2, 3):
            self.add_session(number, age_minutes=500 - 100 * number)

        class Mixed(FakeRunner):
            def __call__(inner, system, text, model, budget):
                inner.calls.append({"input": text})
                if "tag2" in text:
                    return "not json at all"
                raise review.RunnerError("claude timed out")

        runner = Mixed([])
        self.cli("run", runner=runner)
        self.assertEqual(len(runner.calls), 3)
        self.assertEqual(self.run_state()["consecutive_failures"], 0)

    def test_an_outage_stops_after_two_sessions(self):
        for number in range(1, 6):
            self.add_session(number, age_minutes=100 * number)
        runner = FakeRunner(review.RunnerError("claude failed (exit 1)"))
        code, out, errout = self.cli("run", "--json", runner=runner)
        self.assertEqual(code, 2)
        self.assertEqual(len(runner.calls), 2)
        data = json.loads(out)
        self.assertEqual((data["status"], data["failed"], data["calls"]), ("failed", 2, 2))
        self.assertEqual(self.run_state()["consecutive_failures"], 1)

    def test_state_is_saved_after_a_runner_failure(self):
        first = self.add_session(1, age_minutes=300)
        self.add_session(2, age_minutes=200)

        class FailThenKill(FakeRunner):
            def __call__(inner, *args):
                inner.calls.append({})
                if len(inner.calls) == 1:
                    raise review.RunnerError("claude timed out")
                raise RuntimeError("killed after the failure")

        with self.assertRaises(RuntimeError):
            self.cli("run", runner=FailThenKill([]))
        self.assertEqual(self.run_state()["sessions"][first]["count"], 1)

    def test_the_backoff_follows_a_failure_and_a_clean_run_resets_it(self):
        self.add_session(1, age_minutes=200)
        self.add_session(2, age_minutes=100)
        self.cli("run", "--if-due", runner=FakeRunner(review.RunnerError("claude timed out")))
        runner = FakeRunner([])
        self.cli("run", "--if-due", runner=runner)
        self.assertEqual(runner.calls, [])
        runner, code, _, _ = self.run_cmd()
        self.assertEqual(len(runner.calls), 2)
        self.assertEqual(self.run_state()["consecutive_failures"], 0)

    def test_an_unreadable_review_state_is_a_failure_not_a_traceback(self):
        self.add_session(1)
        self.make_state_dir()
        with open(os.path.join(self.state, "reviewed.json"), "w") as fh:
            fh.write("{broken")
        runner, code, _, errout = self.run_cmd()
        self.assertEqual(code, 2)
        self.assertIn("reviewed.json", errout)
        self.assertNotIn("Traceback", errout)
        self.assertEqual(runner.calls, [])
        self.assertEqual(self.run_state()["consecutive_failures"], 1)

    def test_a_busy_propose_lock_stops_quietly_without_a_failure(self):
        self.add_session(1)
        runner = FakeRunner(review.ReviewBusy("another review is running"))
        code, out, errout = self.cli("run", "--if-due", runner=runner)
        self.assertEqual((code, out, errout), (0, "", ""))
        self.assertEqual(self.run_state()["consecutive_failures"], 0)


class MissingTokenTest(RunCase):
    def setUp(self):
        super().setUp()
        os.remove(os.path.join(self.config_dir, "claude-token"))

    def test_if_due_exits_quietly_and_logs(self):
        self.add_session(1)
        runner, code, out, errout = self.run_cmd("--if-due")
        self.assertEqual((code, out, errout, runner.calls), (0, "", "", []))
        self.assertTrue(any(" no-token " in line for line in self.log_lines()))
        self.assertFalse(os.path.exists(os.path.join(self.state, "index.db")))
        self.assertFalse(os.path.exists(os.path.join(self.state, "run-state.json")))

    def test_without_if_due_it_exits_2_with_the_message(self):
        runner, code, out, errout = self.run_cmd()
        self.assertEqual(code, 2)
        self.assertIn("no token", errout)
        self.assertEqual(runner.calls, [])


class AuthFailureTest(RunCase):
    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.capture = os.path.join(self.tmp, "capture")
        os.makedirs(self.capture)
        patcher = mock.patch.dict(os.environ, {
            "PATH": self.bin + os.pathsep + "/usr/bin" + os.pathsep + "/bin", "KBTEST_OUT": self.capture})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.write_claude_401()
        self.token = os.path.join(self.config_dir, "claude-token")

    def write_claude(self, body):
        path = os.path.join(self.bin, "claude")
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\ncat > /dev/null\necho x >> \"$KBTEST_OUT/calls\"\n" + body)
        os.chmod(path, 0o755)

    def write_claude_script(self, body):
        path = os.path.join(self.bin, "claude")
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\n" + body)
        os.chmod(path, 0o755)

    def write_claude_401(self):
        self.write_claude(
            "printf '%s' '{\"type\":\"result\",\"is_error\":true,\"api_error_status\":401,"
            "\"result\":\"Invalid authentication credentials " + TOKEN + "\"}'\nexit 1\n")

    def write_claude_ok(self):
        self.write_claude("printf '%s' '{\"is_error\":false,\"subtype\":\"success\",\"result\":\"[]\"}'\n")

    def claude_calls(self):
        path = os.path.join(self.capture, "calls")
        if not os.path.exists(path):
            return 0
        with open(path) as fh:
            return len(fh.read().splitlines())

    def everything(self, *outputs):
        parts = list(outputs)
        for name in os.listdir(self.state):
            path = os.path.join(self.state, name)
            if os.path.isfile(path):
                with open(path, "rb") as fh:
                    parts.append(fh.read().decode("utf-8", "replace"))
        return "\n".join(parts)

    def test_an_auth_failure_stops_the_run_and_sets_the_marker(self):
        self.add_session(1, age_minutes=300)
        self.add_session(2, age_minutes=200)
        code, out, errout = self.cli("run", "--if-due", "--verbose")
        self.assertEqual(code, 2)
        self.assertEqual(self.claude_calls(), 1)
        self.assertIn("token was refused", errout)
        state = self.run_state()
        self.assertEqual(state["auth_failed"]["token_mtime_ns"], os.stat(self.token).st_mtime_ns)
        self.assertEqual(state["last_run_result"], "auth-failed")
        self.assertEqual(state["consecutive_failures"], 0)
        self.assertNotIn(TOKEN, self.everything(out, errout))
        self.assertEqual(self.reviewed() if os.path.exists(os.path.join(self.state, "reviewed.json")) else {}, {})

    def test_an_auth_failure_notifies_once_per_marker(self):
        self.add_session(1)
        self.cli("run", "--if-due")
        self.assertEqual(self.notified, [notify.MSG_REJECTED])
        self.assertEqual(self.notify_events, [("token_rejected", None)])
        with mock.patch.dict(os.environ, {"KB_LEARN_NOW": "2026-03-12T12:00:00Z"}):
            self.cli("run", "--if-due")
            self.cli("run")
        self.assertEqual(self.notified, [notify.MSG_REJECTED])
        stamp = os.stat(self.token).st_mtime + 100
        os.utime(self.token, (stamp, stamp))
        with mock.patch.dict(os.environ, {"KB_LEARN_NOW": "2026-03-13T12:00:00Z"}):
            self.cli("run", "--if-due")
        self.assertEqual(self.notified, [notify.MSG_REJECTED, notify.MSG_REJECTED])

    def test_a_failing_notifier_does_not_lose_the_marker_or_change_the_exit(self):
        self.add_session(1)
        with mock.patch.object(notify, "send", side_effect=RuntimeError("channel down")):
            code, out, errout = self.cli("run", "--if-due")
        self.assertEqual(code, 2)
        self.assertEqual(self.run_state()["auth_failed"]["token_mtime_ns"], os.stat(self.token).st_mtime_ns)
        self.assertNotIn("channel down", errout)

    def test_the_auth_notification_text_is_fixed(self):
        self.add_session(1)
        self.cli("run", "--if-due")
        self.assertEqual(self.notified, ["kb-learn: reviewer token rejected; run kb-learn token set"])

    def test_an_auth_failure_without_verbose_prints_exactly_one_line(self):
        self.add_session(1)
        code, out, errout = self.cli("run", "--if-due")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(len(errout.splitlines()), 1)
        self.assertIn("token was refused", errout)
        self.assertNotIn(TOKEN, errout)

    def test_a_budget_stop_follows_its_session_and_does_not_stall_the_queue(self):
        stuck = self.add_session(1, age_minutes=300)
        other = self.add_session(2, age_minutes=200)
        self.write_claude_script(
            'in=$(cat)\necho x >> "$KBTEST_OUT/calls"\n'
            'case "$in" in *tag1*) printf "%s" \'{"is_error":false,"subtype":"error_max_budget_usd","result":"x"}\';;\n'
            '*) printf "%s" \'{"is_error":false,"subtype":"success","result":"[]"}\';; esac\n')
        code, out, errout = self.cli("run", "--if-due")
        self.assertEqual((code, out, errout), (0, "", ""))
        self.assertEqual(self.claude_calls(), 2)
        self.assertEqual(list(self.reviewed()), [other])
        state = self.run_state()
        self.assertEqual((state["sessions"][stuck]["count"], state["consecutive_failures"]), (1, 0))
        for attempt in (2, 3):
            self.cli("run")
            self.assertEqual(self.run_state()["sessions"][stuck]["count"], attempt)
        self.assertTrue(self.run_state()["sessions"][stuck]["failed_permanently"])
        calls = self.claude_calls()
        self.cli("run")
        self.assertEqual(self.claude_calls(), calls)

    def test_the_marker_suppresses_later_runs_until_the_token_file_changes(self):
        self.add_session(1)
        self.cli("run", "--if-due")
        self.assertEqual(self.claude_calls(), 1)
        self.write_claude_ok()
        with mock.patch.dict(os.environ, {"KB_LEARN_NOW": "2026-03-12T12:00:00Z"}):
            code, out, errout = self.cli("run", "--if-due")
            self.assertEqual((code, out, errout), (0, "", ""))
            code, out, errout = self.cli("run")
            self.assertEqual(code, 2)
            self.assertIn("replace it", errout)
            self.assertEqual(self.claude_calls(), 1)
            code, out, _ = self.cli("status")
            self.assertIn("auth_failed: yes", out)
            self.assertIn("next_due: blocked", out)
            stamp = os.stat(self.token).st_mtime + 100
            os.utime(self.token, (stamp, stamp))
            code, out, errout = self.cli("run", "--if-due")
            self.assertEqual((code, errout), (0, ""))
            self.assertEqual(self.claude_calls(), 2)
        self.assertIsNone(self.run_state()["auth_failed"])

    def test_the_token_never_reaches_a_log_or_an_output(self):
        self.add_session(1)
        code, out, errout = self.cli("run", "--verbose", "--json")
        self.assertEqual(code, 2)
        self.assertNotIn(TOKEN, self.everything(out, errout))
        self.assertTrue(self.log_lines())

    def test_on_auth_failure_is_the_one_hook_and_only_writes_the_marker_and_a_log_line(self):
        self.add_session(1)
        calls = []
        real = run.on_auth_failure

        def spy(info):
            calls.append(sorted(info))
            real(info)

        with mock.patch.object(run, "on_auth_failure", spy):
            self.cli("run")
        self.assertEqual(len(calls), 1)
        self.assertTrue(any(" auth-failed " in line for line in self.log_lines()))

    def test_other_error_envelopes_are_not_auth_failures(self):
        self.add_session(1)
        self.write_claude("printf '%s' '{\"is_error\":true,\"api_error_status\":529,\"result\":\"Overloaded\"}'\nexit 1\n")
        code, out, errout = self.cli("run", "--if-due")
        self.assertEqual(code, 0)
        state = self.run_state()
        self.assertIsNone(state["auth_failed"])
        self.assertEqual(state["consecutive_failures"], 0)
        self.assertEqual(next(iter(state["sessions"].values()))["count"], 1)

    def test_a_usage_limit_with_login_text_is_not_an_auth_failure(self):
        self.add_session(1)
        self.write_claude(
            "printf '%s' '{\"is_error\":true,\"api_error_status\":429,\"result\":\"Usage limit reached, run /login to switch plan "
            + TOKEN + "\"}'\nexit 1\n")
        code, out, errout = self.cli("run", "--verbose")
        self.assertEqual(code, 0, errout)
        state = self.run_state()
        self.assertIsNone(state["auth_failed"])
        self.assertNotIn("token was refused", errout)
        self.assertNotIn(TOKEN, self.everything(out, errout))
        self.assertEqual(self.claude_calls(), 1)
        code, out, errout = self.cli("run")
        self.assertEqual(self.claude_calls(), 2)

    def test_a_real_401_through_the_runner_is_still_an_auth_failure(self):
        self.add_session(1)
        code, out, errout = self.cli("run")
        self.assertEqual(code, 2)
        self.assertIsNotNone(self.run_state()["auth_failed"])
        self.assertNotIn(TOKEN, self.everything(out, errout))

    def test_classification(self):
        yes = ['{"is_error": true, "api_error_status": 401, "result": "x"}',
               '{"is_error": true, "result": "Invalid authentication credentials"}',
               '{"is_error": true, "result": "OAuth token has expired. Please run /login"}',
               '{"is_error": true, "result": "authentication_error"}',
               '{"is_error": true, "api_error_type": "authentication_error", "result": "x"}',
               '{"is_error": true, "api_error_status": 401, "result": "Invalid authentication credentials"}',
               '{"is_error": true, "api_error_status": true, "result": "Invalid authentication credentials"}',
               '{"is_error": true, "api_error_status": null, "result": "expired token"}']
        no = ['{"is_error": true, "api_error_status": 500, "result": "boom"}', '{"is_error": false, "result": "401"}',
              'not json', '[]', '{"is_error": true, "api_error_status": true, "result": "x"}',
              '{"is_error": true, "result": 5}',
              '{"is_error": true, "api_error_status": 429, "result": "You are on the highest plan. Run /login to switch to an API account."}',
              '{"is_error": true, "api_error_status": 529, "result": "Overloaded, retry after 401 ms"}',
              '{"is_error": true, "api_error_status": 500, "api_error_type": "authentication_error", "result": "x"}',
              '{"is_error": true, "result": "Please run /login"}',
              '{"is_error": true, "result": "retry after 401 ms"}',
              '{"is_error": true, "api_error_status": 403, "result": "Invalid authentication credentials"}']
        for raw in yes:
            with self.subTest(raw):
                self.assertTrue(review.is_auth_failure(raw))
        for raw in no:
            with self.subTest(raw):
                self.assertFalse(review.is_auth_failure(raw))

    def test_the_reviewer_child_gets_the_recursion_guard_variable(self):
        self.write_claude('env > "$KBTEST_OUT/env"\nprintf \'%s\' \'{"is_error":false,"subtype":"success","result":"[]"}\'\n')
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_X": "1"}):
            review.default_runner("system", "input", "sonnet", "0.5")
        with open(os.path.join(self.capture, "env")) as fh:
            self.assertIn(review.CHILD_ENV + "=1\n", fh.read())


class StatusTest(RunCase):
    def write_fresh_meta(self):
        with open(os.path.join(self.config_dir, "claude-token.meta.json"), "w") as fh:
            json.dump({"created": "2026-03-01T00:00:00Z", "lifetime_days": 365, "source": "adopt"}, fh)

    def test_status_line_prints_the_count_or_nothing(self):
        self.write_fresh_meta()
        code, out, errout = self.cli("status", "--line")
        self.assertEqual((code, out, errout), (0, "", ""))
        self.add_session(1)
        self.run_cmd(runner=FakeRunner([proposal()]))
        code, out, errout = self.cli("status", "--line")
        self.assertEqual((code, out, errout), (0, "kb-learn: 1 proposals waiting (kb-learn review list)\n", ""))

    def test_status_line_never_errors_loudly(self):
        self.write_fresh_meta()
        self.write_config("{broken")
        with mock.patch.object(review, "count_pending", side_effect=RuntimeError("boom")):
            code, out, errout = self.cli("status", "--line")
        self.assertEqual((code, out, errout), (0, "", ""))
        code, out, errout = self.cli("status", "--line")
        self.assertEqual((code, errout), (0, ""))

    def test_status_shows_the_run_fields(self):
        code, out, _ = self.cli("status")
        self.assertEqual(code, 0)
        for line in ("last_run: never", "next_due: now", "consecutive_failures: 0", "auth_failed: no",
                     "failed_permanently: 0"):
            self.assertIn(line + "\n", out)
        self.add_session(1)
        self.run_cmd()
        code, out, _ = self.cli("status")
        self.assertIn("last_run: %s (ok)\n" % NOW, out)
        self.assertIn("next_due: 2026-03-10T18:00:00Z\n", out)

    def test_status_shows_the_backoff(self):
        self.write_run_state(last_run_started=NOW, consecutive_failures=2, last_run_result="failed")
        code, out, _ = self.cli("status")
        self.assertIn("consecutive_failures: 2\n", out)
        self.assertIn("next_due: 2026-03-11T12:00:00Z\n", out)

    def test_a_bad_run_state_exits_2(self):
        self.make_state_dir()
        for text in ("{broken", '{"extra": 1}', json.dumps(dict(run.blank_state(), consecutive_failures=-1)),
                     json.dumps(dict(run.blank_state(), sessions={"../x": {"count": 1, "reason": "", "failed_permanently": False}})),
                     json.dumps(dict(run.blank_state(), last_run_started="yesterday"))):
            with self.subTest(text):
                with open(os.path.join(self.state, "run-state.json"), "w") as fh:
                    fh.write(text)
                self.assertEqual(self.cli("status")[0], 2)
                self.assertEqual(self.run_cmd("--if-due")[1], 2)


class DryRunTest(RunCase):
    def test_dry_run_changes_nothing_and_calls_nothing(self):
        self.add_session(1, age_minutes=300)
        self.add_session(2, age_minutes=5)
        self.add_session(3, age_minutes=400, humans=2)
        self.assertEqual(self.cli("index")[0], 0)
        before = self.state_snapshot()
        os.remove(os.path.join(self.config_dir, "claude-token"))
        runner, code, out, errout = self.run_cmd("--dry-run")
        self.assertEqual((code, errout, runner.calls), (0, "", []))
        self.assertEqual(self.state_snapshot(), before)
        self.assertIn("candidates: 1\n", out)
        self.assertIn("excluded_too_recent: 1\n", out)
        self.assertIn("excluded_few_human_turns: 1\n", out)
        self.assertIn("token: missing\n", out)
        self.assertIn("would_review: %s" % session_id(1)[:8], out)
        self.assertNotIn("tag1", out)

    def test_dry_run_lists_only_as_many_sessions_as_the_spend_limit_allows(self):
        for number in range(1, 8):
            self.add_session(number, age_minutes=100 * number)
        self.assertEqual(self.cli("index")[0], 0)
        self.write_config('{"run_max_sessions": 6}')
        runner, code, out, _ = self.run_cmd("--dry-run", "--json")
        data = json.loads(out)
        self.assertEqual((data["candidates"], len(data["would_review"])), (7, 5))
        self.write_config('{"run_max_usd": 20, "run_max_sessions": 3}')
        runner, code, out, _ = self.run_cmd("--dry-run", "--json")
        self.assertEqual(len(json.loads(out)["would_review"]), 3)

    def test_dry_run_without_a_state_dir_creates_nothing(self):
        runner, code, out, _ = self.run_cmd("--dry-run", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["index"], "none")
        self.assertFalse(os.path.exists(self.state))

    def test_dry_run_says_why_it_is_not_due(self):
        self.write_run_state(last_run_started=run.iso(NOW_TS - HOUR))
        runner, code, out, _ = self.run_cmd("--dry-run")
        self.assertIn("due: no (interval)", out)
        self.assertIn("next_due: ", out)


class LogTest(RunCase):
    def test_log_lines_are_plain_and_the_file_is_private(self):
        self.add_session(1)
        self.run_cmd(runner=FakeRunner([proposal()]))
        lines = self.log_lines()
        self.assertTrue(lines)
        for line in lines:
            self.assertRegex(line, LINE_RE)
        text = "\n".join(lines)
        for secret in (QUOTE_ONE, "tag1", "formatter", TOKEN):
            self.assertNotIn(secret, text)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.state, "run.log")).st_mode), 0o600)
        self.assertIn(" run-start ", text)
        self.assertIn(" run-end ", text)
        self.assertIn(" session-ok " + session_id(1)[:8], text)

    def test_the_log_rotates_at_200_kb(self):
        self.make_state_dir()
        path = os.path.join(self.state, "run.log")
        with open(path, "w") as fh:
            fh.write("x" * (200 * 1024))
        self.run_cmd()
        self.assertTrue(os.path.exists(path + ".1"))
        self.assertLess(os.path.getsize(path), 2000)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_verbose_copies_log_lines_to_stderr(self):
        self.add_session(1)
        runner, code, out, errout = self.run_cmd("--verbose")
        self.assertIn(" run-start ", errout)
        runner, code, out, errout = self.run_cmd()
        self.assertEqual(errout, "")


class ConfigTest(RunCase):
    def test_defaults(self):
        cfg = cli.load_config()
        self.assertEqual((cfg["run_interval_hours"], cfg["run_quiet_minutes"], cfg["run_max_sessions"],
                          cfg["run_max_minutes"], cfg["run_max_usd"]), (6, 30, 5, 10, 2.5))

    def test_boundaries_are_accepted(self):
        for key, low, high in (("run_interval_hours", 1, 168), ("run_quiet_minutes", 0, 1440),
                               ("run_max_sessions", 1, 50), ("run_max_minutes", 1, 60), ("run_max_usd", 0.5, 20)):
            for value in (low, high):
                with self.subTest(key=key, value=value):
                    self.write_config(json.dumps({key: value}))
                    self.assertEqual(cli.load_config()[key], value)

    def test_bad_values_exit_2(self):
        bad = ['{"run_interval_hours": 0}', '{"run_interval_hours": 169}', '{"run_interval_hours": 1.5}',
               '{"run_interval_hours": "6"}', '{"run_interval_hours": true}', '{"run_quiet_minutes": -1}',
               '{"run_quiet_minutes": 1441}', '{"run_max_sessions": 0}', '{"run_max_sessions": 51}',
               '{"run_max_minutes": 0}', '{"run_max_minutes": 61}', '{"run_max_usd": 0.49}', '{"run_max_usd": 20.5}',
               '{"run_max_usd": "2"}', '{"run_max_usd": true}', '{"run_max_usd": null}', '{"run_max_usd": 1e999}',
               '{"run_max_usd": NaN}', '{"run_max_usd": 1, "run_max_usd": 2}', '{"run_interval": 6}']
        for text in bad:
            with self.subTest(text):
                self.write_config(text)
                with self.assertRaises(cli.ConfigError):
                    cli.load_config()
                self.assertEqual(self.cli("status")[0], 2)

    def test_max_sessions_flag_is_range_checked(self):
        for value in ("0", "51", "x"):
            self.assertEqual(self.run_cmd("--max-sessions", value)[1], 1)



class RoleRunner(object):
    """One fake for both calls: the system prompt says which one it is. calls holds the roles in order."""

    def __init__(self, reviewer=None, judging=None):
        self.reviewer = reviewer
        self.judging = judging if judging is not None else keep()
        self.calls = []
        self.reviews = 0

    @property
    def roles(self):
        return [c["role"] for c in self.calls]

    def __call__(self, system_prompt, input_text, model, max_budget):
        role = "judge" if system_prompt == judge.SYSTEM_PROMPT else "review"
        self.calls.append({"role": role, "model": model, "budget": max_budget, "input": input_text})
        if role == "review":
            self.reviews += 1
            out = self.reviewer if self.reviewer is not None else [proposal(slug="run-formatter-%d" % self.reviews)]
        else:
            out = self.judging
        if callable(out):
            out = out(input_text)
        if isinstance(out, BaseException):
            raise out
        return out if isinstance(out, str) else json.dumps(out)


def proposal_id(number, n=1):
    return session_id(number)[:8] + "-%d" % n


class JudgeRunCase(RunCase):
    JUDGE = True

    def judgments(self):
        return judge.load_judgments(self.state)

    def staged_bytes(self):
        found = {}
        for base, _, names in os.walk(os.path.join(self.state, "proposals")):
            for name in names:
                with open(os.path.join(base, name), "rb") as fh:
                    found[os.path.join(base, name)] = fh.read()
        return found

    def events(self, name):
        return [line for line in self.log_lines() if " %s " % name in line]

    def stage_without_the_judge(self, *numbers):
        self.write_config('{"judge_enabled": false}')
        for number in numbers:
            self.add_session(number)
        runner, code, _, errout = self.run_cmd(runner=RoleRunner())
        self.assertEqual(code, 0, errout)
        self.write_config("{}")
        return runner


class JudgeRunTest(JudgeRunCase):
    def test_a_session_is_judged_right_after_it_is_staged(self):
        self.add_session(1)
        runner, code, out, errout = self.run_cmd("--json", runner=RoleRunner())
        self.assertEqual((code, errout), (0, ""))
        self.assertEqual(runner.roles, ["review", "judge"])
        self.assertEqual((runner.calls[1]["model"], runner.calls[1]["budget"]), ("opus", "0.5"))
        record = self.judgments()[proposal_id(1)]
        self.assertEqual((record["verdict"], record["reason"], record["model"]), ("keep", "ok", "opus"))
        summary = json.loads(out)
        self.assertEqual((summary["calls"], summary["judge_calls"], summary["judged"], summary["worst_case_usd"]),
                         (2, 1, 1, 1.0))
        ok = self.events("judge-ok")
        self.assertEqual(len(ok), 1)
        self.assertIn("id=%s" % proposal_id(1), ok[0])
        self.assertIn("verdict=keep", ok[0])
        self.assertIn("reason=ok", ok[0])
        for line in self.log_lines():
            self.assertRegex(line, LINE_RE)

    def test_the_judge_never_changes_the_staged_proposal(self):
        self.stage_without_the_judge(1)
        before = self.staged_bytes()
        runner, code, _, _ = self.run_cmd(runner=RoleRunner(judging=drop()))
        self.assertEqual((code, runner.roles), (0, ["judge"]))
        self.assertEqual(self.staged_bytes(), before)
        self.assertEqual(self.judgments()[proposal_id(1)]["verdict"], "drop")

    def test_leftover_unjudged_proposals_are_judged_at_the_end_of_a_run(self):
        self.stage_without_the_judge(1, 2)
        runner, code, out, errout = self.run_cmd("--json", runner=RoleRunner())
        self.assertEqual((code, runner.roles), (0, ["judge", "judge"]))
        self.assertEqual(sorted(self.judgments()), [proposal_id(1), proposal_id(2)])
        again, code, _, _ = self.run_cmd(runner=RoleRunner())
        self.assertEqual(again.calls, [])

    def test_a_failed_proposal_is_retried_by_later_runs_up_to_the_attempt_cap(self):
        self.stage_without_the_judge(1)
        for expected in (1, 2, 3):
            runner, code, _, _ = self.run_cmd(runner=RoleRunner(judging="not json"))
            self.assertEqual((code, runner.roles), (0, ["judge"]))
            self.assertEqual(self.judgments()[proposal_id(1)]["attempts"], expected)
        runner, code, _, _ = self.run_cmd(runner=RoleRunner(judging="not json"))
        self.assertEqual(runner.calls, [])

    def test_a_proposal_is_tried_once_per_run(self):
        self.add_session(1)
        runner, code, _, _ = self.run_cmd(runner=RoleRunner(judging="not json"))
        self.assertEqual(runner.roles, ["review", "judge"])
        self.assertEqual(self.judgments()[proposal_id(1)]["attempts"], 1)

    def test_judge_enabled_false_calls_nothing(self):
        self.stage_without_the_judge(1)
        self.write_config('{"judge_enabled": false}')
        self.add_session(2)
        runner, code, _, _ = self.run_cmd(runner=RoleRunner())
        self.assertEqual((code, runner.roles), (0, ["review"]))
        self.assertFalse(os.path.exists(os.path.join(self.state, "judgments.json")))
        self.assertEqual(self.events("judge-ok") + self.events("judge-skipped"), [])

    def test_an_ambiguous_id_is_never_judged(self):
        for tail in ("1111-4111-8111-111111111111", "2222-4222-8222-222222222222"):
            sid = "aaaaaaaa-" + tail
            path = os.path.join(self.projects, "p" + tail[:4], "s.jsonl")
            texts = ["please " + QUOTE_ONE + ", tag", "no, " + QUOTE_TWO + " because they add noise",
                     "also " + QUOTE_THREE + " since the tool rewrites it", "thanks, that works now"]
            write_jsonl(path, session_records(texts, session=sid))
            os.utime(path, (NOW_TS - 7200, NOW_TS - 7200))
        self.write_config('{"judge_enabled": false}')
        self.assertEqual(self.run_cmd(runner=RoleRunner())[1], 0)
        self.write_config("{}")
        runner, code, _, _ = self.run_cmd(runner=RoleRunner())
        self.assertEqual((code, runner.calls), (0, []))
        self.assertFalse(os.path.exists(os.path.join(self.state, "judgments.json")))


class JudgeSpendTest(JudgeRunCase):
    def test_a_refused_judge_call_leaves_the_proposal_unjudged_with_no_strike(self):
        self.write_config('{"run_max_usd": 0.5}')
        self.add_session(1)
        runner, code, _, _ = self.run_cmd(runner=RoleRunner())
        self.assertEqual((code, runner.roles), (0, ["review"]))
        skipped = self.events("judge-skipped")
        self.assertTrue(skipped and all("reason=spend" in line for line in skipped))
        self.assertFalse(os.path.exists(os.path.join(self.state, "judgments.json")))
        state = self.run_state()
        self.assertEqual((state["sessions"], state["consecutive_failures"], state["last_run_result"]), ({}, 0, "ok"))
        self.assertEqual(len(self.staged_bytes()), 1)

    def test_the_session_check_counts_the_judge_calls_already_made(self):
        self.write_config('{"run_max_usd": 1.0}')
        self.add_session(1)
        self.add_session(2)
        runner, code, out, _ = self.run_cmd("--json", runner=RoleRunner())
        self.assertEqual(runner.roles, ["review", "judge"])
        self.assertEqual(json.loads(out)["status"], "spend-cap")
        self.assertEqual(json.loads(out)["worst_case_usd"], 1.0)

    def test_the_spend_check_uses_the_judge_cap(self):
        self.write_config('{"run_max_usd": 0.6, "judge_max_usd_per_call": 0.1}')
        self.add_session(1)
        runner, code, _, _ = self.run_cmd("--json", runner=RoleRunner())
        self.assertEqual(runner.roles, ["review", "judge"])
        self.assertEqual(runner.calls[1]["budget"], "0.1")

    def test_a_time_cap_skips_the_judge_without_a_strike(self):
        self.write_config('{"run_max_minutes": 1}')
        self.add_session(1)
        ticks = iter(range(10 ** 6))
        real = run.clock
        with mock.patch.object(run, "clock", lambda: real() + (next(ticks) // 4) * 40):
            runner, code, _, _ = self.run_cmd(runner=RoleRunner())
        skipped = self.events("judge-skipped")
        self.assertEqual(code, 0)
        self.assertEqual(self.run_state()["sessions"], {})
        if runner.roles == ["review"]:
            self.assertTrue(all("reason=time-cap" in line for line in skipped))

    def test_the_worst_case_bound_counts_the_judge_calls(self):
        cfg = cli.load_config()
        self.assertEqual(run.worst_case_bound(cfg), 2.5)
        cfg = dict(cfg, run_max_usd=20.0, run_max_sessions=2, judge_max_usd_per_call=0.1)
        self.assertEqual(run.worst_case_bound(cfg), round(2 * (0.5 + review.MAX_PROPOSALS * 0.1), 2))
        self.assertEqual(run.worst_case_bound(dict(cfg, judge_enabled=False)), 1.0)
        self.assertEqual(run.worst_case_bound(dict(cfg, run_max_usd=1.0)), 1.0)

    def test_the_worst_case_bound_counts_the_leftover_pass(self):
        cfg = dict(cli.load_config(), run_max_sessions=1, judge_max_usd_per_call=0.05, run_max_usd=2.5)
        self.assertEqual(run.worst_case_bound(cfg), 1.0)
        self.assertEqual(run.worst_case_bound(cfg, leftover=20), 2.0)
        self.assertEqual(run.worst_case_bound(cfg, leftover=40), 2.5)
        self.assertEqual(run.worst_case_bound(cfg, leftover=400), 2.5)
        self.assertEqual(run.judge_call_bound(cfg, 7), review.MAX_PROPOSALS + 7)
        self.assertEqual(run.worst_case_bound(dict(cfg, judge_enabled=False), leftover=40), 0.5)

    def test_dry_run_counts_the_leftover_unjudged_proposals(self):
        self.stage_without_the_judge(1, 2)
        self.write_config('{"run_max_usd": 20, "run_max_sessions": 1, "judge_max_usd_per_call": 0.1}')
        runner, code, out, _ = self.run_cmd("--dry-run", "--json", runner=RoleRunner())
        report = json.loads(out)
        self.assertEqual(runner.calls, [])
        self.assertEqual(report["judge"]["leftover_unjudged"], 2)
        self.assertEqual(report["judge"]["max_calls"], review.MAX_PROPOSALS + 2)
        self.assertEqual(report["judge"]["worst_case_usd"], round(0.5 + (review.MAX_PROPOSALS + 2) * 0.1, 2))
        self.assertIn("(2 unjudged now)", self.run_cmd("--dry-run", runner=RoleRunner())[2])

    def test_a_proposal_of_the_judge_family_is_skipped_with_no_call_and_no_attempt(self):
        self.stage_without_the_judge(1)
        for base, _, names in os.walk(os.path.join(self.state, "proposals")):
            for name in names:
                path = os.path.join(base, name)
                with open(path, encoding="utf-8") as fh:
                    data = json.load(fh)
                data["model"] = "claude-opus-4-5"
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(data, fh)
        runner, code, _, errout = self.run_cmd(runner=RoleRunner())
        self.assertEqual((code, errout), (0, ""))
        self.assertNotIn("judge", runner.roles)
        self.assertEqual(self.judgments(), {})
        fails = self.events("judge-fail")
        self.assertEqual(len(fails), 1)
        self.assertIn("kind=model", fails[0])

    def test_dry_run_reports_the_judge_worst_case_and_calls_nothing(self):
        self.write_config('{"run_max_usd": 20, "run_max_sessions": 2, "judge_max_usd_per_call": 0.1}')
        runner, code, out, _ = self.run_cmd("--dry-run", "--json", runner=RoleRunner())
        report = json.loads(out)
        self.assertEqual(runner.calls, [])
        self.assertEqual(report["judge"]["max_calls"], 2 * review.MAX_PROPOSALS)
        self.assertEqual(report["judge"]["worst_case_usd"], 3.0)
        text = self.run_cmd("--dry-run", runner=RoleRunner())[2]
        self.assertIn("judge: opus, up to 20 calls", text)


class JudgeFailureTest(JudgeRunCase):
    def test_a_judge_failure_never_strikes_a_session(self):
        kinds = (("not json", "schema"), (review.RunnerError("claude timed out"), "runner"),
                 (review.ModelOutputError("bad envelope"), "output"))
        for answer, kind in kinds:
            with self.subTest(kind=kind):
                shutil.rmtree(self.state, ignore_errors=True)
                self.add_session(1)
                runner, code, _, errout = self.run_cmd(runner=RoleRunner(judging=answer))
                self.assertEqual((code, errout), (0, ""))
                state = self.run_state()
                self.assertEqual((state["sessions"], state["consecutive_failures"], state["last_run_result"]),
                                 ({}, 0, "ok"))
                record = self.judgments()[proposal_id(1)]
                self.assertEqual((record["verdict"], record["attempts"]), ("unjudged", 1))
                fails = self.events("judge-fail")
                self.assertEqual(len(fails), 1)
                self.assertIn("kind=%s" % kind, fails[0])

    def test_an_auth_failure_from_the_judge_sets_the_marker_and_notifies_once(self):
        self.add_session(1)
        self.add_session(2)
        runner, code, _, errout = self.run_cmd(runner=RoleRunner(judging=review.AuthError(review.AUTH_MESSAGE)))
        self.assertEqual(code, 2)
        self.assertIn("token was refused", errout)
        self.assertEqual(runner.roles, ["review", "judge"])
        state = self.run_state()
        self.assertIsNotNone(state["auth_failed"])
        self.assertEqual(state["last_run_result"], "auth-failed")
        self.assertEqual(self.notified, [notify.MSG_REJECTED])
        self.assertEqual(len(self.events("auth-failed")), 1)
        self.assertFalse(os.path.exists(os.path.join(self.state, "judgments.json")))
        later, code, _, _ = self.run_cmd("--if-due", runner=RoleRunner())
        self.assertEqual((code, later.calls, len(self.notified)), (0, [], 1))

    def test_an_unreadable_judgments_file_stops_judging_and_not_the_run(self):
        self.add_session(1)
        os.makedirs(self.state, 0o700, exist_ok=True)
        with open(os.path.join(self.state, "judgments.json"), "w") as fh:
            fh.write("not json")
        runner, code, _, _ = self.run_cmd(runner=RoleRunner())
        self.assertEqual((code, runner.roles), (0, ["review"]))
        self.assertTrue(any("reason=state" in line for line in self.events("judge-skipped")))
        self.assertEqual(self.run_state()["last_run_result"], "ok")

    def test_a_kill_in_the_middle_of_a_judge_call_leaves_it_unjudged_and_the_locks_free(self):
        self.add_session(1)
        runner = RoleRunner(judging=run.RunInterrupted(signal.SIGTERM))
        _, code, _, _ = self.run_cmd(runner=runner)
        self.assertEqual((code, runner.roles), (128 + signal.SIGTERM, ["review", "judge"]))
        self.assertFalse(os.path.exists(os.path.join(self.state, "judgments.json")))
        self.assertEqual(len(self.staged_bytes()), 1)
        self.assertEqual(self.run_state()["last_run_result"], "interrupted")
        for taker in (run.take_lock, lambda state: self.take_review_lock(state)):
            fd = taker(self.state)
            self.assertIsNotNone(fd)
            os.close(fd)
        again, code, _, _ = self.run_cmd(runner=RoleRunner())
        self.assertEqual((code, again.roles), (0, ["judge"]))

    def take_review_lock(self, state):
        fd = os.open(os.path.join(state, review.LOCK_NAME), os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd


if __name__ == "__main__":
    unittest.main()
