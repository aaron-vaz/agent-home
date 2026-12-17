"""Tests for `kb-learn notify setup`. Run: python3 -I kb/learn/tests/test_notify_setup.py

Offline, fake HOME, no real notification channel. The terminal gate is the real one (decide.has_terminal): tests give the
command a stdin and stdout that report isatty() true or false, the way a pty or a pipe would.
"""
from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import re
import stat
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
LEARN = os.path.dirname(HERE)
sys.path.insert(0, LEARN)
sys.path.insert(0, HERE)

import cli  # noqa: E402
import notify  # noqa: E402
import notify_setup  # noqa: E402
import review  # noqa: E402
from test_notify import NotifyCase  # noqa: E402

BASE = "https://ha.example.org"
ID_RE = re.compile(r"notify-kb-learn-test-box-[0-9a-f]{32}")


class Stream(io.StringIO):
    def __init__(self, tty):
        super().__init__()
        self.tty = tty

    def isatty(self):
        return self.tty


class SetupCase(NotifyCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch("socket.gethostname", lambda: "Test-Box.local")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.webhook = os.path.join(self.home, ".config", "agent-home", "ha-webhook")
        self.config = os.path.join(self.home, ".config", "agent-home", "notify.json")

    def setup_cmd(self, *argv, stdin_tty=True, stdout_tty=True):
        """Runs `kb-learn notify setup ...`. Returns (code, stdout, stderr)."""
        out, errout = Stream(stdout_tty), Stream(False)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errout), \
                mock.patch("sys.stdin", Stream(stdin_tty)):
            try:
                code = cli.main(["notify", "setup"] + list(argv))
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), errout.getvalue()

    def tree(self, root=None):
        found = set()
        for folder, names, files in os.walk(root or self.home):
            for name in names + files:
                found.add(os.path.join(folder, name))
        return found

    def webhook_id(self, out):
        found = ID_RE.findall(out)
        self.assertEqual(len(found), 1, out)
        return found[0]

    def mode(self, path):
        return stat.S_IMODE(os.stat(path).st_mode)

    def ok(self, *argv):
        code, out, errout = self.setup_cmd("--base-url", BASE, *argv)
        self.assertEqual((code, errout), (0, ""), out)
        return out

    def assert_refused(self, argv, text, before=None):
        before = self.tree() if before is None else before
        code, out, errout = self.setup_cmd(*argv)
        self.assertEqual(code, 2, (out, errout))
        self.assertIn(text, errout)
        self.assertEqual(out, "")
        self.assertNotIn("notify-kb-learn", out + errout)
        self.assertEqual(self.tree(), before)


class TerminalGateTest(SetupCase):
    def test_a_non_terminal_stdout_refuses_and_writes_nothing(self):
        before = self.tree()
        code, out, errout = self.setup_cmd("--base-url", BASE, stdout_tty=False)
        self.assertEqual(code, 2)
        self.assertIn("terminal", errout)
        self.assertNotIn("notify-kb-learn", out + errout)
        self.assertEqual(self.tree(), before)

    def test_a_non_terminal_stdin_refuses_and_writes_nothing(self):
        before = self.tree()
        code, out, errout = self.setup_cmd("--base-url", BASE, stdin_tty=False)
        self.assertEqual(code, 2)
        self.assertIn("terminal", errout)
        self.assertNotIn("notify-kb-learn", out + errout)
        self.assertEqual(self.tree(), before)

    def test_no_flag_or_variable_lifts_the_gate(self):
        before = self.tree()
        with mock.patch.dict(os.environ, {"KB_LEARN_TEST": "1", "KB_LEARN_CHILD": "", "CI": "1"}):
            code, out, errout = self.setup_cmd("--base-url", BASE, "--rotate", "--machine", "x", stdout_tty=False)
        self.assertEqual(code, 2)
        self.assertEqual(self.tree(), before)

    def test_without_a_base_url_or_desktop_only_it_refuses(self):
        self.assert_refused([], "--base-url")


class WriteTest(SetupCase):
    def test_the_id_is_made_here_and_the_url_passes_the_client_validator(self):
        out = self.ok()
        webhook_id = self.webhook_id(out)
        with open(self.webhook) as fh:
            content = fh.read()
        self.assertEqual(content, BASE + "/api/webhook/" + webhook_id + "\n")
        self.assertEqual(notify.check_webhook_url(content.strip()), content.strip())
        self.assertEqual(notify.load_config(), {"url": content.strip()})
        with open(self.config) as fh:
            self.assertEqual(json.load(fh), {"ha_webhook_file": self.webhook})

    def test_modes_are_600_and_the_new_folder_is_700(self):
        old = os.umask(0o000)
        self.addCleanup(os.umask, old)
        self.ok()
        self.assertEqual(self.mode(self.webhook), 0o600)
        self.assertEqual(self.mode(self.config), 0o600)
        self.assertEqual(self.mode(os.path.dirname(self.webhook)), 0o700)
        self.assertEqual(self.mode(os.path.join(self.home, ".config")), 0o700)

    def test_no_temp_file_is_left_behind(self):
        self.ok()
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.webhook))), ["ha-webhook", "notify.json"])

    def test_output_shows_the_machine_the_id_the_paths_and_the_next_steps_but_not_the_url(self):
        out = self.ok()
        self.assertIn("machine: test-box", out)
        self.assertIn("credential", out)
        self.assertIn(self.webhook, out)
        self.assertIn("docs/ha/kb_learn_notice.yaml", out)
        self.assertIn("kb-learn notify test", out)
        self.assertNotIn(BASE, out)
        self.assertNotIn("/api/webhook", out)

    def test_the_id_appears_nowhere_except_the_terminal_print_and_the_webhook_file(self):
        out = self.ok()
        webhook_id = self.webhook_id(out)
        for path in self.tree(self.tmp):
            if os.path.isfile(path) and path != self.webhook:
                with open(path, "rb") as fh:
                    self.assertNotIn(webhook_id.encode(), fh.read(), path)
        self.assertEqual(self.log_text(), "")

    def test_each_run_makes_a_new_id(self):
        first = self.webhook_id(self.ok())
        second = self.webhook_id(self.ok("--rotate"))
        self.assertNotEqual(first, second)

    def test_a_trailing_slash_and_a_port_are_accepted(self):
        out = self.ok()
        os.remove(self.webhook)
        for base in ("http://ha.local:8123", "https://ha.example.org/"):
            code, out, errout = self.setup_cmd("--base-url", base, "--rotate")
            self.assertEqual((code, errout), (0, ""))
            with open(self.webhook) as fh:
                self.assertEqual(fh.read(), base.rstrip("/") + "/api/webhook/" + self.webhook_id(out) + "\n")

    def test_a_file_outside_the_default_folder_is_used_and_named_in_notify_json(self):
        target = os.path.join(self.tmp, "elsewhere", "hook")
        self.ok("--file", target)
        self.assertEqual(self.mode(target), 0o600)
        self.assertEqual(self.mode(os.path.dirname(target)), 0o700)
        self.assertEqual(notify.load_config()["url"].split("/")[2], "ha.example.org")
        with open(self.config) as fh:
            self.assertEqual(json.load(fh), {"ha_webhook_file": target})

    def test_a_relative_file_is_refused(self):
        self.assert_refused(["--base-url", BASE, "--file", "hook"], "absolute")


class BaseUrlTest(SetupCase):
    def test_a_bad_base_url_is_refused_and_the_message_never_echoes_it(self):
        for bad in ("https://user:pw@ha.example.org", "https://ha.example.org/path", "ftp://ha.example.org",
                    "https://ha.example.org?x=1", "https://ha.example.org#frag", "ha.example.org", "https://",
                    "https://ha.example.org:", "https://ha.example.org:99999", "https://ha.example.org/a/b",
                    "https://ha.example.org with space", ""):
            before = self.tree()
            code, out, errout = self.setup_cmd("--base-url", bad)
            self.assertEqual(code, 2, bad)
            self.assertIn("--base-url", errout)
            for piece in ("pw", "#frag", "?x=1", "/path"):
                self.assertNotIn(piece, errout)
            self.assertEqual((out, self.tree()), ("", before), bad)


class MachineTest(SetupCase):
    def test_the_default_is_the_lowercase_first_label_made_safe(self):
        with mock.patch("socket.gethostname", lambda: "My_Mac Pro.local"):
            out = self.ok()
        self.assertIn("machine: my-mac-pro", out)
        self.assertRegex(out, r"notify-kb-learn-my-mac-pro-[0-9a-f]{32}")

    def test_a_hostname_that_cannot_be_made_valid_asks_for_machine(self):
        with mock.patch("socket.gethostname", lambda: "___.local"):
            self.assert_refused(["--base-url", BASE], "--machine")

    def test_machine_is_validated(self):
        for bad in ("Bad", "-x", "a b", "a" * 32, "", "x/y"):
            self.assert_refused(["--base-url", BASE, "--machine=" + bad], "machine")

    def test_machine_is_used(self):
        out = self.ok("--machine", "work-laptop")
        self.assertRegex(out, r"notify-kb-learn-work-laptop-[0-9a-f]{32}")


class OverwriteTest(SetupCase):
    def test_an_existing_file_is_refused_without_rotate_and_left_alone(self):
        first = self.webhook_id(self.ok())
        with open(self.webhook) as fh:
            before = fh.read()
        self.assert_refused(["--base-url", BASE], "--rotate")
        with open(self.webhook) as fh:
            self.assertEqual(fh.read(), before)
        second = self.webhook_id(self.ok("--rotate"))
        with open(self.webhook) as fh:
            self.assertTrue(fh.read().strip().endswith(second))
        self.assertNotEqual(first, second)
        self.assertEqual(self.mode(self.webhook), 0o600)

    def test_a_symlink_target_is_refused_and_its_destination_untouched(self):
        os.makedirs(os.path.dirname(self.webhook))
        destination = os.path.join(self.tmp, "destination")
        with open(destination, "w") as fh:
            fh.write("keep\n")
        os.symlink(destination, self.webhook)
        for extra in ([], ["--rotate"]):
            self.assert_refused(["--base-url", BASE] + extra, "symlink")
        with open(destination) as fh:
            self.assertEqual(fh.read(), "keep\n")

    def test_a_directory_target_is_refused(self):
        os.makedirs(self.webhook)
        self.assert_refused(["--base-url", BASE, "--rotate"], "regular file")

    def test_the_reviewer_token_file_is_refused_by_path_and_by_hard_link(self):
        os.makedirs(self.config_dir)
        token = review.token_path()
        with open(token, "w") as fh:
            fh.write("reviewer-token-value-0123456789\n")
        os.chmod(token, 0o600)
        link = os.path.join(self.tmp, "hardlink")
        os.link(token, link)
        for target in (token, link):
            before = self.tree()
            code, out, errout = self.setup_cmd("--base-url", BASE, "--file", target, "--rotate")
            self.assertEqual(code, 2, target)
            self.assertIn("reviewer token", errout)
            self.assertEqual(self.tree(), before)
        with open(token) as fh:
            self.assertEqual(fh.read(), "reviewer-token-value-0123456789\n")

    def test_a_different_notify_json_is_refused_without_rotate_before_the_webhook_file_is_written(self):
        path = self.write_notify_json({"ha_webhook_file": "/somewhere/else"})
        with open(path) as fh:
            before = fh.read()
        self.assert_refused(["--base-url", BASE], "notify.json")
        self.assertFalse(os.path.exists(self.webhook))
        with open(path) as fh:
            self.assertEqual(fh.read(), before)
        self.ok("--rotate")
        with open(path) as fh:
            self.assertEqual(json.load(fh), {"ha_webhook_file": self.webhook})

    def test_an_identical_notify_json_is_kept(self):
        self.ok()
        stamp = os.stat(self.config).st_mtime_ns
        self.ok("--rotate")
        self.assertEqual(os.stat(self.config).st_mtime_ns, stamp)

    def test_an_invalid_notify_json_counts_as_different(self):
        os.makedirs(os.path.dirname(self.config))
        with open(self.config, "w") as fh:
            fh.write("{not json")
        os.chmod(self.config, 0o600)
        self.assert_refused(["--base-url", BASE], "notify.json")

    def test_a_notify_json_symlink_is_refused(self):
        os.makedirs(os.path.dirname(self.config))
        os.symlink(os.path.join(self.tmp, "x"), self.config)
        self.assert_refused(["--base-url", BASE, "--rotate"], "symlink")


class PartialFailureTest(SetupCase):
    def test_a_notify_json_failure_names_what_exists_and_prints_no_id(self):
        real = notify_setup.write_private

        def failing(path, text):
            if path == self.config:
                raise OSError(errno.EACCES, "Permission denied")
            return real(path, text)
        with mock.patch.object(notify_setup, "write_private", failing):
            code, out, errout = self.setup_cmd("--base-url", BASE)
        self.assertEqual(code, 2)
        self.assertIn(self.webhook, errout)
        self.assertIn("--rotate", errout)
        self.assertTrue(os.path.exists(self.webhook))
        self.assertFalse(os.path.exists(self.config))
        self.assertEqual(out, "")
        with open(self.webhook) as fh:
            webhook_id = fh.read().strip().rsplit("/", 1)[1]
        self.assertNotIn(webhook_id, out + errout)
        self.assertNotIn(BASE, out + errout)

    def test_a_webhook_file_failure_writes_nothing(self):
        with mock.patch.object(notify_setup, "write_private", side_effect=OSError(errno.ENOSPC, "No space")):
            code, out, errout = self.setup_cmd("--base-url", BASE)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("nothing was changed", errout)
        self.assertFalse(os.path.exists(self.webhook))


class DesktopOnlyTest(SetupCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(notify, "PLATFORM", "darwin")
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(notify, "_send_ha", side_effect=AssertionError("the HA channel must not run"))
        self.ha = patcher.start()
        self.addCleanup(patcher.stop)

    def test_it_writes_nothing_and_needs_no_terminal(self):
        before = self.tree()
        code, out, errout = self.setup_cmd("--desktop-only", stdin_tty=False, stdout_tty=False)
        self.assertEqual((code, errout), (0, ""))
        self.assertEqual(self.tree(), before)
        self.assertFalse(os.path.exists(os.path.dirname(self.config)))
        self.assertEqual(out.splitlines()[:2], ["desktop: ok", "home assistant: not configured"])
        self.assertIn("without --desktop-only", out)
        self.assertEqual([call[-1] for call in self.calls("osascript")], [notify.MSG_TEST])
        self.ha.assert_not_called()

    def test_it_reports_a_configured_webhook_without_calling_it_or_printing_it(self):
        server = self.server()
        path = self.write_ha_config(server.url)
        with open(path, "rb") as fh:
            before = fh.read()
        code, out, errout = self.setup_cmd("--desktop-only")
        self.assertEqual((code, errout), (0, ""))
        self.assertIn("home assistant: configured", out)
        self.assertNotIn("notify-", out.replace("notification", ""))
        self.assertNotIn(server.url, out)
        self.assertEqual(server.requests, [])
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), before)

    def test_a_headless_machine_says_no_channel_is_active_and_exits_0(self):
        empty = os.path.join(self.tmp, "empty-bin")
        os.makedirs(empty)
        with mock.patch.dict(os.environ, {"PATH": empty}):
            code, out, errout = self.setup_cmd("--desktop-only")
        self.assertEqual((code, errout), (0, ""))
        self.assertEqual(out.splitlines()[:2], ["desktop: skipped", "home assistant: not configured"])
        self.assertIn("no channel is active", out)
        self.assertEqual(self.calls("osascript") + self.calls("notify-send"), [])

    def test_a_desktop_channel_that_fails_exits_2(self):
        with mock.patch.dict(os.environ, {"KBTEST_EXIT": "1"}):
            code, out, errout = self.setup_cmd("--desktop-only")
        self.assertEqual(code, 2)
        self.assertEqual(out.splitlines()[0], "desktop: failed")

    def test_an_invalid_notify_json_is_reported_and_exits_2(self):
        os.makedirs(os.path.dirname(self.config))
        with open(self.config, "w") as fh:
            fh.write('{"ha_webhook_file": 3}')
        os.chmod(self.config, 0o600)
        code, out, errout = self.setup_cmd("--desktop-only")
        self.assertEqual(code, 2)
        self.assertIn("home assistant: invalid config", out)

    def test_every_other_option_is_an_argument_error(self):
        before = self.tree()
        for extra in (["--base-url", BASE], ["--machine", "x"], ["--file", "/x/y"], ["--rotate"]):
            code, out, errout = self.setup_cmd("--desktop-only", *extra)
            self.assertEqual(code, 2, extra)
            self.assertIn("--desktop-only", errout)
            self.assertEqual(out, "")
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.calls("osascript"), [])



class NotifyTestOutputTest(SetupCase):
    def test_notify_test_output_is_unchanged(self):
        with mock.patch.object(notify, "PLATFORM", "darwin"):
            code, out, errout = self.cli("notify", "test")
        self.assertEqual((code, out.splitlines()), (0, ["macos: ok", "linux: skipped", "ha: skipped"]))


if __name__ == "__main__":
    unittest.main()
