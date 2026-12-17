"""Tests for the reviewer token record, its notices and the token commands. Run: python3 -I kb/learn/tests/test_token.py

Offline. The clock comes from KB_LEARN_NOW (honoured only with KB_LEARN_TEST=1). notify.send is replaced by a
recorder unless a test needs the real channels, and then fake osascript and notify-send are first on PATH.
"""
from __future__ import annotations

import io
import json
import os
import re
import stat
import subprocess
import sys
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
import tokenmeta  # noqa: E402
from test_notify import NotifyCase  # noqa: E402

REAL_SEND = notify.send
CREATED = "2026-01-01T00:00:00Z"
SECRET = "tok-test-0123456789abcdefghij-invented"
OLD_SECRET = "old-token-0123456789-abcdef"
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def mode_of(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def days_msg(days):
    return "kb-learn: reviewer token expires in %s; run kb-learn token set" % days


class TokenCase(NotifyCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"KB_LEARN_TEST": "1"})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(review.CHILD_ENV, None)
        self.sent = []

        self.events = []

        def fake_send(code, message, log=None, days=None):
            self.events.append((code, days))
            self.sent.append(message)
            return {"macos": "ok", "linux": "skipped", "ha": "skipped"}

        patcher = mock.patch.object(notify, "send", fake_send)
        patcher.start()
        self.addCleanup(patcher.stop)

    @property
    def token_path(self):
        return os.path.join(self.config_dir, "claude-token")

    @property
    def meta_path(self):
        return os.path.join(self.config_dir, "claude-token.meta.json")

    def at(self, stamp):
        os.environ["KB_LEARN_NOW"] = stamp

    def write_token(self, text=SECRET + "\n"):
        os.makedirs(self.config_dir, exist_ok=True)
        with open(self.token_path, "w") as fh:
            fh.write(text)
        os.chmod(self.token_path, 0o600)

    def write_meta(self, created=CREATED, life=365, source="adopt"):
        os.makedirs(self.config_dir, exist_ok=True)
        with open(self.meta_path, "w") as fh:
            json.dump({"created": created, "lifetime_days": life, "source": source}, fh)

    def with_stdin(self, text, *argv):
        with mock.patch.object(sys, "stdin", io.StringIO(text)):
            return self.cli(*argv)

    def written_files_text(self):
        """Everything the config dir and the state dir hold, except the token file itself."""
        parts = []
        for base in (self.config_dir, self.state):
            for name in os.listdir(base) if os.path.isdir(base) else []:
                path = os.path.join(base, name)
                if os.path.isfile(path) and path != self.token_path:
                    with open(path, errors="replace") as fh:
                        parts.append(fh.read())
        return "\n".join(parts)


class TokenSetTest(TokenCase):
    def test_writes_the_token_and_the_meta_with_mode_600(self):
        self.at("2026-03-10T12:00:00Z")
        code, out, errout = self.with_stdin(SECRET + "\n", "token", "set")
        self.assertEqual((code, errout), (0, ""))
        self.assertEqual(out, "token saved; expires 2027-03-10T12:00:00Z\n")
        with open(self.token_path) as fh:
            self.assertEqual(fh.read(), SECRET + "\n")
        self.assertEqual(mode_of(self.token_path), 0o600)
        self.assertEqual(mode_of(self.meta_path), 0o600)
        with open(self.meta_path) as fh:
            self.assertEqual(json.load(fh), {"created": "2026-03-10T12:00:00Z", "lifetime_days": 365, "source": "token-set"})
        self.assertNotIn(SECRET, out + errout + self.written_files_text())

    def test_mode_is_600_whatever_the_umask(self):
        old = os.umask(0)
        try:
            self.with_stdin(SECRET, "token", "set")
        finally:
            os.umask(old)
        self.assertEqual(mode_of(self.token_path), 0o600)
        self.assertEqual(mode_of(self.meta_path), 0o600)

    def test_a_missing_config_dir_is_created_private(self):
        self.assertFalse(os.path.exists(self.config_dir))
        self.with_stdin(SECRET, "token", "set")
        self.assertEqual(mode_of(self.config_dir), 0o700)

    def test_bad_shapes_are_refused_and_never_echoed(self):
        bad = ["", "\n", "short-token", "x" * 19, "x" * 4097, "two words " + "y" * 20, SECRET + "\n" + SECRET,
               "ok-" + "z" * 20 + chr(7), "tab" + chr(9) + "here" + "q" * 20, "uni-" + chr(233) * 25]
        for text in bad:
            code, out, errout = self.with_stdin(text, "token", "set")
            self.assertEqual(code, 2, repr(text))
            self.assertEqual(out, "")
            self.assertIn("token refused", errout)
            for piece in text.split():
                if len(piece) > 8:
                    self.assertNotIn(piece, out + errout)
            self.assertFalse(os.path.exists(self.token_path), repr(text))
            self.assertFalse(os.path.exists(self.meta_path))

    def test_accepts_the_boundary_lengths(self):
        for length in (20, 4096):
            code, out, errout = self.with_stdin("a" * length + "\n", "token", "set")
            self.assertEqual(code, 0, errout)

    def test_an_existing_token_survives_a_failed_write(self):
        self.write_token(OLD_SECRET + "\n")
        with mock.patch.object(os, "replace", side_effect=OSError(5, "disk")):
            code, out, errout = self.with_stdin(SECRET, "token", "set")
        self.assertEqual(code, 2)
        with open(self.token_path) as fh:
            self.assertEqual(fh.read(), OLD_SECRET + "\n")
        self.assertEqual([n for n in os.listdir(self.config_dir) if n.endswith(".tmp")], [])
        self.assertNotIn(SECRET, out + errout)

    def test_a_new_token_replaces_the_old_and_resets_the_meta(self):
        self.at("2026-03-10T12:00:00Z")
        self.with_stdin(SECRET, "token", "set")
        self.at("2026-06-10T12:00:00Z")
        self.with_stdin("another-token-0123456789-abc", "token", "set")
        with open(self.token_path) as fh:
            self.assertEqual(fh.read(), "another-token-0123456789-abc\n")
        with open(self.meta_path) as fh:
            self.assertEqual(json.load(fh)["created"], "2026-06-10T12:00:00Z")

    def test_a_terminal_gets_a_hidden_prompt(self):
        class Tty(io.StringIO):
            def isatty(self):
                return True

        with mock.patch.object(sys, "stdin", Tty("")), mock.patch("getpass.getpass", return_value=SECRET) as prompt:
            code, out, errout = self.cli("token", "set")
        self.assertEqual(code, 0, errout)
        self.assertEqual(prompt.call_count, 1)
        with open(self.token_path) as fh:
            self.assertEqual(fh.read(), SECRET + "\n")


class AdoptTest(TokenCase):
    def test_adopt_uses_the_token_file_time(self):
        self.write_token()
        stamp = run.parse_iso("2026-12-14T09:30:00Z")
        os.utime(self.token_path, (stamp, stamp))
        code, out, errout = self.cli("token", "adopt")
        self.assertEqual((code, errout), (0, ""))
        self.assertIn("2027-12-14T09:30:00Z", out)
        with open(self.meta_path) as fh:
            self.assertEqual(json.load(fh), {"created": "2026-12-14T09:30:00Z", "lifetime_days": 365, "source": "adopt"})
        self.assertEqual(mode_of(self.meta_path), 0o600)

    def test_adopt_refuses_an_existing_meta_unless_forced(self):
        self.write_token()
        self.write_meta(created="2020-01-01T00:00:00Z")
        code, out, errout = self.cli("token", "adopt")
        self.assertEqual(code, 2)
        self.assertIn("--force", errout)
        with open(self.meta_path) as fh:
            self.assertEqual(json.load(fh)["created"], "2020-01-01T00:00:00Z")
        code, out, errout = self.cli("token", "adopt", "--force")
        self.assertEqual(code, 0, errout)
        with open(self.meta_path) as fh:
            self.assertEqual(json.load(fh)["created"], tokenmeta.fmt_time(int(os.stat(self.token_path).st_mtime)))

    def test_adopt_needs_a_token_file(self):
        code, out, errout = self.cli("token", "adopt")
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(self.meta_path))


class StatusTest(TokenCase):
    def status(self, stamp):
        self.at(stamp)
        code, out, errout = self.cli("token", "status", "--json")
        self.assertEqual((code, errout), (0, ""))
        return json.loads(out)

    def test_day_arithmetic_floors_and_warns_at_30(self):
        self.write_token()
        self.write_meta()
        table = [
            ("2026-11-30T23:59:59Z", "ok", 31),
            ("2026-12-01T00:00:00Z", "ok", 31),
            ("2026-12-01T00:00:01Z", "warn", 30),
            ("2026-12-02T00:00:00Z", "warn", 30),
            ("2026-12-02T00:00:01Z", "warn", 29),
            ("2026-12-31T00:00:00Z", "warn", 1),
            ("2026-12-31T00:00:01Z", "warn", 0),
            ("2026-12-31T23:59:59Z", "warn", 0),
            ("2027-01-01T00:00:00Z", "expired", 0),
            ("2027-06-01T00:00:00Z", "expired", 0),
        ]
        for stamp, state, days in table:
            info = self.status(stamp)
            self.assertEqual((info["state"], info["days_left"]), (state, days), stamp)
        info = self.status("2026-03-01T00:00:00Z")
        self.assertEqual((info["created"], info["expires"], info["source"]), (CREATED, "2027-01-01T00:00:00Z", "adopt"))

    def test_no_token_and_no_meta(self):
        self.assertEqual(self.status("2026-03-01T00:00:00Z")["state"], "no-token")
        self.write_meta()
        self.assertEqual(self.status("2026-03-01T00:00:00Z")["state"], "no-token")
        os.remove(self.meta_path)
        self.write_token()
        self.assertEqual(self.status("2026-03-01T00:00:00Z")["state"], "no-meta")

    def test_the_text_form(self):
        self.write_token()
        self.write_meta()
        self.at("2026-12-10T00:00:00Z")
        code, out, errout = self.cli("token", "status")
        self.assertEqual(out.splitlines(), ["token: warn", "token_days_left: 22", "token_created: " + CREATED,
                                            "token_expires: 2027-01-01T00:00:00Z"])

    def test_a_bad_meta_exits_2_in_status_and_is_quiet_in_the_line(self):
        self.write_token()
        for text in ("not json", '{"created": "yesterday", "lifetime_days": 365, "source": "adopt"}',
                     '{"created": "%s", "lifetime_days": 0, "source": "adopt"}' % CREATED,
                     '{"created": "%s", "lifetime_days": 365, "source": "other"}' % CREATED,
                     '{"created": "%s", "lifetime_days": 365, "source": "adopt", "extra": 1}' % CREATED):
            with open(self.meta_path, "w") as fh:
                fh.write(text)
            self.assertEqual(self.cli("token", "status")[0], 2, text)
            code, out, errout = self.cli("status", "--line")
            self.assertEqual((code, out), (0, ""))


class CheckTest(TokenCase):
    def setUp(self):
        super().setUp()
        self.write_token()
        self.write_meta()

    def check(self, stamp, *extra):
        self.at(stamp)
        return self.cli("token", "check", *extra)

    def notify_state(self):
        with open(os.path.join(self.state, "notify-state.json")) as fh:
            return json.load(fh)

    def test_check_without_notify_prints_the_notice_and_sends_nothing(self):
        code, out, errout = self.check("2026-12-20T00:00:00Z")
        self.assertEqual((code, errout), (0, ""))
        self.assertEqual(out, "kb-learn: reviewer token expires in 12 days (kb-learn token set)\n")
        self.assertEqual(self.sent, [])
        self.assertFalse(os.path.exists(os.path.join(self.state, "notify-state.json")))

    def test_check_is_silent_when_the_token_is_fine(self):
        code, out, errout = self.check("2026-03-01T00:00:00Z", "--notify")
        self.assertEqual((code, out, errout), (0, "", ""))
        self.assertEqual(self.sent, [])

    def test_one_notification_per_threshold(self):
        expected = [
            (["2026-12-02T00:00:00Z", "2026-12-10T00:00:00Z", "2026-12-15T00:00:00Z"], [days_msg("30 days")]),
            (["2026-12-25T00:00:00Z", "2026-12-25T06:00:00Z"], [days_msg("7 days")]),
            (["2026-12-30T12:00:00Z", "2026-12-31T12:00:00Z"], [days_msg("1 day")]),
            (["2027-01-01T00:00:00Z", "2027-02-01T00:00:00Z"], [notify.MSG_EXPIRED]),
        ]
        sent_so_far = []
        for stamps, messages in expected:
            for stamp in stamps:
                self.check(stamp, "--notify")
            sent_so_far += messages
            self.assertEqual(self.sent, sent_so_far)
        self.assertEqual(mode_of(os.path.join(self.state, "notify-state.json")), 0o600)
        self.assertEqual([code for code, _ in self.events],
                         ["token_expiring", "token_expiring", "token_expiring", "token_expired"])
        for (code, days), message in zip(self.events, self.sent):
            if code == "token_expired":
                self.assertIsNone(days)
                continue
            self.assertEqual(message, notify.expiry_message(days))

    def test_a_late_first_check_sends_one_message_and_marks_every_crossed_threshold(self):
        self.check("2026-12-27T00:00:00Z", "--notify")
        self.assertEqual(self.sent, [days_msg("5 days")])
        self.assertEqual(self.notify_state(), {"token_created": CREATED, "sent": ["30", "7"]})
        self.check("2026-12-10T00:00:00Z", "--notify")
        self.check("2026-12-28T00:00:00Z", "--notify")
        self.assertEqual(len(self.sent), 1)

    def test_a_new_token_resets_the_record(self):
        self.check("2026-12-25T00:00:00Z", "--notify")
        self.assertEqual(len(self.sent), 1)
        self.write_meta(created="2026-01-02T00:00:00Z")
        self.check("2026-12-25T00:00:00Z", "--notify")
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.notify_state()["token_created"], "2026-01-02T00:00:00Z")

    def test_token_set_resets_the_record_end_to_end(self):
        self.check("2026-12-25T00:00:00Z", "--notify")
        self.at("2026-12-25T00:00:00Z")
        self.with_stdin(SECRET, "token", "set")
        self.check("2027-12-01T00:00:00Z", "--notify")
        self.assertEqual(len(self.sent), 2)

    def test_a_message_nobody_received_is_tried_again(self):
        failed = {"macos": "skipped", "linux": "skipped", "ha": "failed"}
        with mock.patch.object(notify, "send", return_value=failed) as sender:
            self.check("2026-12-25T00:00:00Z", "--notify")
            self.check("2026-12-25T01:00:00Z", "--notify")
        self.assertEqual(sender.call_count, 2)
        self.assertFalse(os.path.exists(os.path.join(self.state, "notify-state.json")))

    def test_a_broken_notify_state_is_replaced(self):
        os.makedirs(self.state, mode=0o700)
        with open(os.path.join(self.state, "notify-state.json"), "w") as fh:
            fh.write("[1, 2")
        self.check("2026-12-25T00:00:00Z", "--notify")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.notify_state()["sent"], ["30", "7"])

    def test_no_meta_sends_nothing(self):
        os.remove(self.meta_path)
        code, out, errout = self.check("2026-12-25T00:00:00Z", "--notify")
        self.assertEqual(self.sent, [])
        self.assertEqual(out, "kb-learn: reviewer token has no expiry record (kb-learn token adopt)\n")

    def test_real_channels_get_the_fixed_text(self):
        with mock.patch.object(notify, "send", REAL_SEND), mock.patch.object(notify, "PLATFORM", "darwin"):
            self.check("2026-12-25T00:00:00Z", "--notify")
        self.assertEqual(self.calls("osascript")[0][-1], days_msg("7 days"))

    def test_the_webhook_gets_the_event_and_the_days_left_but_no_text(self):
        server = self.server()
        self.write_ha_config(server.url)
        with mock.patch.object(notify, "send", REAL_SEND):
            self.check("2026-12-25T00:00:00Z", "--notify")
            self.check("2027-01-01T00:00:00Z", "--notify")
        self.assertEqual([json.loads(r["body"]) for r in server.requests],
                         [{"event": "token_expiring", "days": 7}, {"event": "token_expired"}])


class ParallelNotifyTest(TokenCase):
    """Real processes, real channels (fake osascript and notify-send that sleep): one message per threshold."""

    PROCESSES = 6

    def setUp(self):
        super().setUp()
        self.write_token()
        self.write_meta()
        self.fake_bin = os.path.join(self.tmp, "slow-bin")
        os.makedirs(self.fake_bin)
        for name in ("osascript", "notify-send"):
            path = os.path.join(self.fake_bin, name)
            with open(path, "w") as fh:
                fh.write('#!/bin/sh\necho "$0" >> "$KBTEST_OUT/slow-calls"\nsleep 1\n')
            os.chmod(path, 0o755)

    def check_in_parallel(self, stamp):
        env = dict(os.environ)
        env.update(PATH=self.fake_bin + os.pathsep + "/usr/bin" + os.pathsep + "/bin", KB_LEARN_NOW=stamp,
                   KB_LEARN_TEST="1")
        procs = [subprocess.Popen([sys.executable, "-I", os.path.join(LEARN, "cli.py"), "token", "check", "--notify"],
                                  env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for _ in range(self.PROCESSES)]
        for proc in procs:
            out, errout = proc.communicate(timeout=60)
            self.assertEqual((proc.returncode, errout), (0, b""))

    def slow_calls(self):
        path = os.path.join(self.capture, "slow-calls")
        if not os.path.exists(path):
            return []
        with open(path) as fh:
            return fh.read().splitlines()

    def test_parallel_checks_send_one_message_per_threshold(self):
        self.check_in_parallel("2026-12-25T00:00:00Z")
        self.assertEqual(len(self.slow_calls()), 1)
        self.assertEqual(self.log_text().count(" token-notified "), 1)
        with open(os.path.join(self.state, "notify-state.json")) as fh:
            self.assertEqual(json.load(fh)["sent"], ["30", "7"])
        self.assertEqual(mode_of(os.path.join(self.state, tokenmeta.NOTIFY_LOCK_NAME)), 0o600)
        self.check_in_parallel("2026-12-25T01:00:00Z")
        self.assertEqual(len(self.slow_calls()), 1)

    def test_a_later_threshold_sends_once_more(self):
        self.check_in_parallel("2026-12-25T00:00:00Z")
        self.check_in_parallel("2026-12-30T12:00:00Z")
        self.assertEqual(len(self.slow_calls()), 2)


class CheckConfigErrorTest(TokenCase):
    """A bad state dir under token check --notify is one line and exit 2, never a traceback."""

    def setUp(self):
        super().setUp()
        self.write_token()
        self.write_meta()
        self.at("2026-12-25T00:00:00Z")

    def assert_one_line_exit_2(self, needle):
        code, out, errout = self.cli("token", "check", "--notify")
        self.assertEqual(code, 2, errout)
        self.assertEqual(out, "")
        self.assertEqual(len(errout.strip().splitlines()), 1, errout)
        self.assertTrue(errout.startswith("kb-learn: "), errout)
        self.assertIn(needle, errout)
        self.assertNotIn("Traceback", errout)
        self.assertEqual(self.sent, [])

    def test_a_state_dir_open_to_others(self):
        os.makedirs(self.state)
        os.chmod(self.state, 0o755)
        self.assert_one_line_exit_2("chmod 700")

    def test_a_state_dir_that_is_a_file(self):
        with open(self.state, "w") as fh:
            fh.write("x")
        self.assert_one_line_exit_2("not a directory")

    def test_a_state_dir_inside_the_repo(self):
        os.environ["KB_LEARN_STATE"] = os.path.join(cli.REPO_ROOT, "never-created-state-dir")
        self.assert_one_line_exit_2("inside the agent-home repo")
        self.assertFalse(os.path.exists(os.path.join(cli.REPO_ROOT, "never-created-state-dir")))

    def test_without_notify_the_state_dir_is_not_needed(self):
        os.makedirs(self.state)
        os.chmod(self.state, 0o755)
        code, out, errout = self.cli("token", "check")
        self.assertEqual((code, errout), (0, ""))


class RunIntegrationTest(TokenCase):
    def make_state_not_due(self):
        os.makedirs(self.state, mode=0o700)
        rs = run.blank_state()
        rs["last_run_started"] = "2026-12-24T23:00:00Z"
        run.save_run_state(self.state, rs)

    def run_if_due(self):
        self.at("2026-12-25T00:00:00Z")
        return self.cli("run", "--if-due")

    def test_run_checks_the_token_before_the_due_guard(self):
        self.write_token()
        self.write_meta()
        self.make_state_not_due()
        code, out, errout = self.run_if_due()
        self.assertEqual((code, out, errout), (0, "", ""))
        self.assertEqual(self.sent, [days_msg("7 days")])
        self.run_if_due()
        self.assertEqual(len(self.sent), 1)

    def test_a_poke_without_a_meta_writes_nothing(self):
        self.write_token()
        self.make_state_not_due()
        before = sorted(os.listdir(self.state))
        self.run_if_due()
        self.assertEqual(sorted(os.listdir(self.state)), before)
        self.assertEqual(self.sent, [])

    def test_a_broken_meta_never_blocks_the_run(self):
        self.write_token()
        with open(self.meta_path, "w") as fh:
            fh.write("garbage")
        code, out, errout = self.run_if_due()
        self.assertEqual((code, out, errout), (0, "", ""))

    def test_the_check_is_not_run_in_a_reviewer_child_or_a_dry_run(self):
        self.write_token()
        self.write_meta()
        self.at("2026-12-25T00:00:00Z")
        self.cli("run", "--dry-run")
        with mock.patch.dict(os.environ, {review.CHILD_ENV: "1"}):
            self.cli("run", "--if-due")
        self.assertEqual(self.sent, [])


class StatusLineTest(TokenCase):
    def line(self, stamp, pending=0):
        self.at(stamp)
        with mock.patch.object(review, "count_pending", return_value=pending):
            code, out, errout = self.cli("status", "--line")
        self.assertEqual((code, errout), (0, ""))
        self.assertIsNone(CONTROL.search(out))
        return out.splitlines()

    def test_nothing_when_all_is_fine(self):
        self.write_token()
        self.write_meta()
        self.assertEqual(self.line("2026-03-01T00:00:00Z"), [])
        self.assertEqual(self.line("2026-12-01T00:00:00Z"), [])

    def test_warn_expired_and_no_meta_lines(self):
        self.write_token()
        self.write_meta()
        self.assertEqual(self.line("2026-12-20T00:00:00Z"),
                         ["kb-learn: reviewer token expires in 12 days (kb-learn token set)"])
        self.assertEqual(self.line("2026-12-31T12:00:00Z"),
                         ["kb-learn: reviewer token expires in 0 days (kb-learn token set)"])
        self.assertEqual(self.line("2027-01-01T00:00:00Z"), ["kb-learn: reviewer token has expired (kb-learn token set)"])
        os.remove(self.meta_path)
        self.assertEqual(self.line("2026-12-20T00:00:00Z"),
                         ["kb-learn: reviewer token has no expiry record (kb-learn token adopt)"])

    def test_proposals_line_comes_first_and_at_most_two_lines(self):
        self.write_token()
        self.write_meta()
        lines = self.line("2026-12-20T00:00:00Z", pending=3)
        self.assertEqual(lines, ["kb-learn: 3 proposals waiting (kb-learn review list)",
                                 "kb-learn: reviewer token expires in 12 days (kb-learn token set)"])

    def test_no_token_file_means_no_notice(self):
        self.write_meta()
        self.assertEqual(self.line("2027-06-01T00:00:00Z"), [])

    def test_full_status_prints_the_token_state(self):
        self.write_token()
        self.write_meta()
        self.at("2026-12-20T00:00:00Z")
        code, out, errout = self.cli("status")
        self.assertIn("token: warn\n", out)
        self.assertIn("token_days_left: 12\n", out)


if __name__ == "__main__":
    unittest.main()
