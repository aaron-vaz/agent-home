"""Tests for kb-learn notifications. Run: python3 -I kb/learn/tests/test_notify.py

Offline: fake osascript and notify-send first on PATH, and a Home Assistant stand-in HTTP server on 127.0.0.1.
Nothing here can reach a real notification centre or a real network.
"""
from __future__ import annotations

import http.server
import json
import os
import re
import signal
import socket
import stat
import sys
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
LEARN = os.path.dirname(HERE)
sys.path.insert(0, LEARN)
sys.path.insert(0, HERE)

import notify  # noqa: E402
import review  # noqa: E402
import run  # noqa: E402
from test_review import ReviewCase  # noqa: E402

# The id is the credential: invented here, and no log line, message or output may hold SECRET_HEX.
SECRET_HEX = "0123456789abcdef0123456789abcdef"
WEBHOOK_ID = "notify-kb-learn-testbox-" + SECRET_HEX
WEBHOOK_PATH = "/api/webhook/" + WEBHOOK_ID
FIXED = re.compile(r"^kb-learn: [A-Za-z0-9 ;:.-]+$")


class HaServer(object):
    """Records every request. status: the reply code. redirect: path to send a 302 to. delay: seconds before replying."""

    def __init__(self, status=200, redirect=None, delay=0):
        self.requests = []
        self.status, self.redirect, self.delay = status, redirect, delay
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_any(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length)
                outer.requests.append({"method": self.command, "path": self.path, "body": body,
                                       "auth": self.headers.get("Authorization"),
                                       "type": self.headers.get("Content-Type")})
                if outer.delay:
                    time.sleep(outer.delay)
                try:
                    if outer.redirect and self.path != outer.redirect:
                        self.send_response(302)
                        self.send_header("Location", outer.redirect)
                    else:
                        self.send_response(outer.status)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                except OSError:
                    pass

            do_POST = do_GET = handle_any

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class NotifyCase(ReviewCase):
    """A fake HOME, fake osascript and notify-send first on PATH, and helpers for the HA config. No tests here."""

    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.tmp, "bin")
        self.capture = os.path.join(self.tmp, "capture")
        os.makedirs(self.bin)
        os.makedirs(self.capture)
        for name in ("osascript", "notify-send"):
            path = os.path.join(self.bin, name)
            with open(path, "w") as fh:
                fh.write('#!/bin/sh\nfor a in "$@"; do printf \'%s\\n\' "$a"; done >> "$KBTEST_OUT/' + name + '.argv"\n'
                         'echo -- >> "$KBTEST_OUT/' + name + '.argv"\nexit "${KBTEST_EXIT:-0}"\n')
            os.chmod(path, 0o755)
        patcher = mock.patch.dict(os.environ, {
            "PATH": self.bin + os.pathsep + "/usr/bin" + os.pathsep + "/bin", "KBTEST_OUT": self.capture})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "KBTEST_EXIT"):
            os.environ.pop(name, None)
        self.addCleanup(self.close_servers)
        self.servers = []

    def close_servers(self):
        for server in self.servers:
            server.close()

    def calls(self, name):
        path = os.path.join(self.capture, name + ".argv")
        if not os.path.exists(path):
            return []
        with open(path) as fh:
            chunks = fh.read().split("\n--\n")
        return [chunk.split("\n") for chunk in chunks if chunk]

    def server(self, **kwargs):
        server = HaServer(**kwargs)
        self.servers.append(server)
        return server

    def write_webhook_file(self, content, mode=0o600, name="ha-webhook"):
        path = os.path.join(self.tmp, name)
        with open(path, "w") as fh:
            fh.write(content)
        os.chmod(path, mode)
        return path

    def write_notify_json(self, config, config_mode=0o600):
        directory = os.path.join(self.home, ".config", "agent-home")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "notify.json")
        with open(path, "w") as fh:
            json.dump(config, fh)
        os.chmod(path, config_mode)
        return path

    def write_ha_config(self, base_url, path=WEBHOOK_PATH, content=None, file_mode=0o600, config_mode=0o600):
        """notify.json and a webhook file that holds base_url + path (or content, verbatim)."""
        webhook = self.write_webhook_file(base_url + path + "\n" if content is None else content, file_mode)
        return self.write_notify_json({"ha_webhook_file": webhook}, config_mode)

    def log(self):
        os.makedirs(self.state, mode=0o700, exist_ok=True)
        return run.RunLog(self.state, False)

    def log_text(self):
        path = os.path.join(self.state, "run.log")
        if not os.path.exists(path):
            return ""
        with open(path) as fh:
            return fh.read()


class DesktopChannelTest(NotifyCase):
    def test_macos_passes_the_text_as_argv_items_and_never_in_the_script(self):
        with mock.patch.object(notify, "PLATFORM", "darwin"):
            results = notify.send(notify.EVENT_EXPIRING, notify.expiry_message(7), days=7)
        self.assertEqual(results, {"macos": "ok", "linux": "skipped", "ha": "skipped"})
        argv = self.calls("osascript")[0]
        message = "kb-learn: reviewer token expires in 7 days; run kb-learn token set"
        self.assertEqual(argv[-2:], ["kb-learn", message])
        scripts = [argv[i + 1] for i, item in enumerate(argv) if item == "-e"]
        self.assertEqual(len(scripts), 3)
        self.assertEqual(scripts[1], "display notification (item 2 of argv) with title (item 1 of argv)")
        self.assertFalse(any("expires" in script for script in scripts))
        self.assertEqual(self.calls("notify-send"), [])

    def test_linux_uses_notify_send_with_fixed_args(self):
        with mock.patch.object(notify, "PLATFORM", "linux"):
            results = notify.send(notify.EVENT_REJECTED, notify.MSG_REJECTED)
        self.assertEqual(results, {"macos": "skipped", "linux": "ok", "ha": "skipped"})
        self.assertEqual(self.calls("notify-send"), [["kb-learn", notify.MSG_REJECTED, ""]][:0] + [
            ["kb-learn", notify.MSG_REJECTED]])
        self.assertEqual(self.calls("osascript"), [])

    def test_a_missing_binary_is_skipped_not_failed(self):
        os.remove(os.path.join(self.bin, "notify-send"))
        with mock.patch.object(notify, "PLATFORM", "linux"), \
                mock.patch.dict(os.environ, {"PATH": self.bin}):
            self.assertEqual(notify.send(notify.EVENT_TEST, "kb-learn: x")["linux"], "skipped")

    def test_a_failing_binary_is_failed_logged_by_name_and_never_raises(self):
        log = self.log()
        with mock.patch.object(notify, "PLATFORM", "darwin"), mock.patch.dict(os.environ, {"KBTEST_EXIT": "3"}):
            results = notify.send(notify.EVENT_EXPIRED, notify.MSG_EXPIRED, log)
        self.assertEqual(results["macos"], "failed")
        self.assertRegex(self.log_text(), r"notify-macos-failed -\n$")

    def test_a_channel_that_raises_does_not_stop_the_others(self):
        log = self.log()
        with mock.patch.object(notify, "PLATFORM", "darwin"), \
                mock.patch.object(notify, "_send_macos", side_effect=RuntimeError("boom with secret-word")):
            results = notify.send(notify.EVENT_TEST, "kb-learn: x", log)
        self.assertEqual(results["macos"], "failed")
        self.assertEqual(results["ha"], "skipped")
        self.assertNotIn("secret-word", self.log_text())

    def test_messages_are_fixed_templates_with_numbers_only(self):
        for text in (notify.MSG_REJECTED, notify.MSG_EXPIRED, notify.MSG_TEST, notify.expiry_message(0),
                     notify.expiry_message(1), notify.expiry_message(30)):
            self.assertRegex(text, FIXED)
        self.assertEqual(notify.expiry_message(1), "kb-learn: reviewer token expires in 1 day; run kb-learn token set")
        self.assertEqual(notify.expiry_message(7), "kb-learn: reviewer token expires in 7 days; run kb-learn token set")


def send_test(message="kb-learn: x", log=None):
    return notify.send(notify.EVENT_TEST, message, log)


class HomeAssistantTest(NotifyCase):
    def test_posts_only_the_event_code_to_the_webhook(self):
        server = self.server()
        self.write_ha_config(server.url)
        results = notify.send(notify.EVENT_REJECTED, notify.MSG_REJECTED)
        self.assertEqual(results["ha"], "ok")
        self.assertEqual(len(server.requests), 1)
        got = server.requests[0]
        self.assertEqual((got["method"], got["path"]), ("POST", WEBHOOK_PATH))
        self.assertEqual(got["type"], "application/json")
        self.assertIsNone(got["auth"])
        self.assertEqual(json.loads(got["body"]), {"event": "token_rejected"})
        self.assertNotIn(b"kb-learn", got["body"])

    def test_the_payload_per_event_has_no_other_keys(self):
        server = self.server()
        self.write_ha_config(server.url)
        notify.send(notify.EVENT_REJECTED, notify.MSG_REJECTED)
        notify.send(notify.EVENT_EXPIRED, notify.MSG_EXPIRED)
        notify.send(notify.EVENT_EXPIRING, notify.expiry_message(7), days=7)
        notify.send(notify.EVENT_TEST, notify.MSG_TEST)
        self.assertEqual([json.loads(r["body"]) for r in server.requests], [
            {"event": "token_rejected"}, {"event": "token_expired"},
            {"event": "token_expiring", "days": 7}, {"event": "test"}])

    def test_event_codes_are_the_documented_strings(self):
        self.assertEqual(notify.EVENTS, ("token_rejected", "token_expired", "token_expiring", "test"))

    def test_days_travels_for_token_expiring_only(self):
        server = self.server()
        self.write_ha_config(server.url)
        for code in (notify.EVENT_REJECTED, notify.EVENT_EXPIRED, notify.EVENT_TEST):
            notify.send(code, "kb-learn: x", days=5)
        self.assertEqual([json.loads(r["body"]) for r in server.requests],
                         [{"event": "token_rejected"}, {"event": "token_expired"}, {"event": "test"}])

    def test_days_zero_is_valid_on_the_last_day(self):
        self.assertEqual(notify.event_payload(notify.EVENT_EXPIRING, 0), {"event": "token_expiring", "days": 0})
        self.assertEqual(notify.expiry_message(0), "kb-learn: reviewer token expires in 0 days; run kb-learn token set")

    def test_days_is_an_int_clamped_to_0_through_365(self):
        server = self.server()
        self.write_ha_config(server.url)
        for days in (0, -5, 1, 30, 365, 400, 10 ** 9):
            notify.send(notify.EVENT_EXPIRING, "kb-learn: x", days=days)
        self.assertEqual([json.loads(r["body"])["days"] for r in server.requests], [0, 0, 1, 30, 365, 365, 365])
        for bad in (7.5, "7", True, None):
            notify.send(notify.EVENT_EXPIRING, "kb-learn: x", days=bad)
        self.assertEqual(len(server.requests), 11)
        for request in server.requests[7:]:
            self.assertEqual(json.loads(request["body"]), {"event": "token_expiring"})

    def test_an_unknown_event_code_is_not_sent(self):
        server = self.server()
        self.write_ha_config(server.url)
        self.assertEqual(notify.send("made_up", "kb-learn: x")["ha"], "failed")
        self.assertEqual(server.requests, [])

    def test_any_2xx_is_ok(self):
        server = self.server(status=204)
        self.write_ha_config(server.url)
        self.assertEqual(send_test()["ha"], "ok")

    def test_a_https_url_is_accepted_by_the_config(self):
        self.write_ha_config("https://ha.example.org")
        self.assertEqual(notify.load_config(), {"url": "https://ha.example.org" + WEBHOOK_PATH})

    def test_no_config_is_skipped_silently(self):
        self.assertEqual(send_test()["ha"], "skipped")
        self.assertEqual(self.log_text(), "")

    def test_a_redirect_is_not_followed(self):
        server = self.server(redirect="/elsewhere")
        self.write_ha_config(server.url)
        log = self.log()
        results = send_test(log=log)
        self.assertEqual(results["ha"], "failed")
        self.assertEqual([r["path"] for r in server.requests], [WEBHOOK_PATH])
        self.assertIn("notify-ha-failed", self.log_text())

    def test_a_500_fails_without_raising(self):
        server = self.server(status=500)
        self.write_ha_config(server.url)
        self.assertEqual(send_test(log=self.log())["ha"], "failed")
        self.assertEqual(len(server.requests), 1)

    def test_a_refused_connection_fails_without_raising(self):
        # A port that is bound but never listening refuses every connection, and no other process can take it while
        # this socket stays open (a closed server's port could be reused by a parallel run).
        held = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(held.close)
        held.bind(("127.0.0.1", 0))
        self.write_ha_config("http://127.0.0.1:%d" % held.getsockname()[1])
        self.assertEqual(send_test(log=self.log())["ha"], "failed")

    def test_a_slow_server_times_out(self):
        # The server would answer after 10 s; the property is that the client gives up at its own 0.3 s timeout,
        # far before that. The wide margin (5 s) keeps a loaded machine from failing the check.
        server = self.server(delay=10)
        self.write_ha_config(server.url)
        started = time.monotonic()
        with mock.patch.object(notify, "TIMEOUT_SECONDS", 0.3):
            self.assertEqual(send_test(log=self.log())["ha"], "failed")
        self.assertLess(time.monotonic() - started, 5)

    def test_a_webhook_file_open_to_others_fails_and_nothing_is_sent(self):
        server = self.server()
        self.write_ha_config(server.url, file_mode=0o644)
        self.assertEqual(send_test(log=self.log())["ha"], "failed")
        self.assertEqual(server.requests, [])

    def test_the_proxy_environment_is_ignored(self):
        server = self.server()
        self.write_ha_config(server.url)
        with mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9"}):
            self.assertEqual(send_test()["ha"], "ok")
        self.assertEqual(len(server.requests), 1)

    def test_a_failing_ha_channel_does_not_stop_the_desktop_channel(self):
        server = self.server(status=500)
        self.write_ha_config(server.url)
        with mock.patch.object(notify, "PLATFORM", "darwin"):
            results = send_test()
        self.assertEqual(results, {"macos": "ok", "linux": "skipped", "ha": "failed"})

    def test_the_webhook_id_never_reaches_a_log_or_an_output(self):
        for status in (500, 200):
            server = self.server(status=status)
            self.write_ha_config(server.url)
            log = self.log()
            send_test(log=log)
        self.write_ha_config("http://127.0.0.1:9", file_mode=0o666)
        send_test(log=log)
        self.write_ha_config("http://127.0.0.1:9", path="/api/webhook/" + WEBHOOK_ID + "?x=1")
        send_test(log=log)
        code, out, errout = self.cli("notify", "test")
        self.assertNotIn(SECRET_HEX, self.log_text() + out + errout)


class ConfigTest(NotifyCase):
    def hang_guard(self, seconds):
        """Fail the running test, not hang it, when it blocks for more than seconds (SIGALRM, main thread only)."""
        def on_alarm(signum, frame):
            raise AssertionError("blocked for more than %d s" % seconds)
        previous = signal.signal(signal.SIGALRM, on_alarm)
        signal.setitimer(signal.ITIMER_REAL, seconds)

        def disarm():
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
        self.addCleanup(disarm)

    def check_refused(self, config, text):
        directory = os.path.join(self.home, ".config", "agent-home")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "notify.json")
        with open(path, "w") as fh:
            fh.write(config)
        os.chmod(path, 0o600)
        code, out, errout = self.cli("notify", "test")
        self.assertEqual(code, 2, errout)
        self.assertIn(text, errout)
        self.assertNotIn(SECRET_HEX, errout)
        self.assertEqual(out, "")
        self.assertEqual(self.calls("osascript") + self.calls("notify-send"), [])

    def check_url_refused(self, content, text, mode=0o600):
        server = self.server()
        webhook = self.write_webhook_file(content, mode)
        self.write_notify_json({"ha_webhook_file": webhook})
        code, out, errout = self.cli("notify", "test")
        self.assertEqual(code, 2, (content, errout))
        self.assertIn(text, errout)
        self.assertNotIn(SECRET_HEX, errout)
        self.assertEqual(out, "")
        self.assertEqual(server.requests, [])
        self.assertNotIn(SECRET_HEX, self.log_text())

    def test_only_ha_webhook_file_is_accepted(self):
        server = self.server()
        self.write_ha_config(server.url)
        code, out, errout = self.cli("notify", "test")
        self.assertEqual(code, 0, errout)
        self.assertIn("ha: ok", out)

    def test_the_old_token_mode_keys_are_unknown_keys(self):
        webhook = self.write_webhook_file("http://127.0.0.1:1" + WEBHOOK_PATH + "\n")
        for key, value in (("ha_url", "http://127.0.0.1:1"), ("ha_token_file", "/x"), ("ha_notify_service", "notify")):
            self.check_refused(json.dumps({"ha_webhook_file": webhook, key: value}), "unknown keys: " + key)
        self.check_refused('{"ha_url": "http://127.0.0.1:1", "ha_token_file": "/x"}', "unknown keys: ha_token_file, ha_url")

    def test_unknown_and_duplicate_keys_and_bad_json_exit_2(self):
        self.check_refused('{"ha_webhook_file": "/x", "ha_webhook_fil": "y"}', "unknown keys: ha_webhook_fil")
        self.check_refused('{"ha_webhook_file": "/a", "ha_webhook_file": "/b"}', "not valid JSON")
        self.check_refused('{"ha_webhook_file": NaN}', "not valid JSON")
        self.check_refused("[1]", "not a JSON object")

    def test_the_webhook_file_key_is_required_and_a_string_with_an_absolute_path(self):
        self.check_refused("{}", "ha_webhook_file")
        self.check_refused('{"ha_webhook_file": 5}', "ha_webhook_file")
        self.check_refused('{"ha_webhook_file": ""}', "ha_webhook_file")
        self.check_refused('{"ha_webhook_file": "rel/path"}', "absolute")
        self.check_refused('{"ha_webhook_file": "~/webhook"}', "absolute")

    def test_a_missing_webhook_file_is_refused(self):
        self.check_refused(json.dumps({"ha_webhook_file": os.path.join(self.tmp, "nope")}), "cannot be opened")

    def test_the_url_scheme_credentials_query_and_fragment_are_checked(self):
        base = "http://127.0.0.1:1"
        for content in ("ftp://127.0.0.1" + WEBHOOK_PATH, "file://" + WEBHOOK_PATH, "127.0.0.1:1" + WEBHOOK_PATH,
                        "http:///api/webhook/" + WEBHOOK_ID, "http://user:pw@127.0.0.1:1" + WEBHOOK_PATH,
                        "http://user@127.0.0.1:1" + WEBHOOK_PATH, "http://:pw@127.0.0.1:1" + WEBHOOK_PATH,
                        base + WEBHOOK_PATH + "?a=1", base + WEBHOOK_PATH + "?", base + WEBHOOK_PATH + "#frag",
                        base + WEBHOOK_PATH + "#", "http://127.0.0.1:notaport" + WEBHOOK_PATH):
            self.check_url_refused(content + "\n", "the URL in ha_webhook_file must be")

    def test_the_url_path_must_be_exactly_the_webhook_path(self):
        base = "http://127.0.0.1:1"
        for path in ("/ha" + WEBHOOK_PATH, "/api/webhook/" + SECRET_HEX, "/api/webhook/notify-short",
                     "/api/webhook/notify-" + "a" * 129, "/api/webhook/notify-", "/api/webhook/notify-bad.id-" + SECRET_HEX,
                     "/api/webhook/notify-" + SECRET_HEX + "/", "/api/webhook/notify-" + SECRET_HEX + "/x",
                     "/api/webhook/notify-" + SECRET_HEX + ";p=1", "/api/webhook//notify-" + SECRET_HEX,
                     "/api/webhook/Notify-" + SECRET_HEX, "/api/services/notify/notify", "/"):
            self.check_url_refused(base + path + "\n", "the URL in ha_webhook_file must be")

    def test_the_id_length_bounds_are_accepted(self):
        for ident in ("notify-" + "a" * 8, "notify-" + "A_-" * 40 + "a" * 8, "notify-" + "b" * 128):
            self.write_ha_config("http://127.0.0.1:1", path="/api/webhook/" + ident)
            self.assertEqual(notify.load_config()["url"], "http://127.0.0.1:1/api/webhook/" + ident)

    def test_the_webhook_file_must_hold_exactly_one_line(self):
        url = "http://127.0.0.1:1" + WEBHOOK_PATH
        for content in (url + "\n" + url + "\n", url + "\n\n", "\n" + url, " " + url, url + " ", url + "\r\n",
                        url + " " + url, "url=" + url + " # note"):
            self.check_url_refused(content, "exactly one line")

    def test_a_webhook_file_without_a_final_newline_is_accepted(self):
        self.write_ha_config("http://127.0.0.1:1", content="http://127.0.0.1:1" + WEBHOOK_PATH)
        self.assertEqual(notify.load_config()["url"], "http://127.0.0.1:1" + WEBHOOK_PATH)

    def test_an_empty_webhook_file_is_refused(self):
        self.check_url_refused("", "is empty")
        self.check_url_refused("\n", "is empty")

    def test_a_non_ascii_or_oversize_webhook_file_is_refused(self):
        path = os.path.join(self.tmp, "non-ascii")
        with open(path, "wb") as fh:
            fh.write(("http://127.0.0.1:1/api/webhook/notify-caf" + chr(233) + SECRET_HEX + "\n").encode("utf-8"))
        os.chmod(path, 0o600)
        self.check_refused(json.dumps({"ha_webhook_file": path}), "one ASCII URL")
        self.check_url_refused("http://127.0.0.1:1" + WEBHOOK_PATH + "\n" + "x" * 5000, "too large")

    def test_a_webhook_file_open_to_group_or_other_is_refused(self):
        for mode in (0o644, 0o640, 0o604, 0o666, 0o660):
            self.check_url_refused("http://127.0.0.1:1" + WEBHOOK_PATH + "\n", "mode 600", mode)

    def test_a_webhook_file_that_is_not_a_regular_file_is_refused(self):
        fifo = os.path.join(self.tmp, "fifo")
        os.mkfifo(fifo, 0o600)
        # A blocking open of a FIFO with no writer never returns: the alarm turns that hang into a failure.
        self.hang_guard(10)
        self.check_refused(json.dumps({"ha_webhook_file": fifo}), "regular file")
        self.check_refused(json.dumps({"ha_webhook_file": self.tmp}), "regular file")

    def reviewer_token(self):
        os.makedirs(self.config_dir, exist_ok=True)
        path = os.path.join(self.config_dir, "claude-token")
        with open(path, "w") as fh:
            fh.write("reviewer-token-0123456789-invented\n")
        os.chmod(path, 0o600)
        return path

    def test_the_reviewer_token_file_is_refused_as_the_webhook_file(self):
        server = self.server()
        path = self.reviewer_token()
        link_dir = os.path.join(self.tmp, "dir-link")
        os.symlink(self.config_dir, link_dir)
        for spelling in (path, os.path.join(self.config_dir, ".", "claude-token"),
                         os.path.join(self.config_dir, "..", os.path.basename(self.config_dir), "claude-token"),
                         os.path.join(link_dir, "claude-token")):
            self.check_refused(json.dumps({"ha_webhook_file": spelling}), "reviewer token file")
        self.assertEqual(server.requests, [])

    def test_a_hard_link_to_the_reviewer_token_is_refused(self):
        reviewer = self.reviewer_token()
        link = os.path.join(self.tmp, "hard-link")
        os.link(reviewer, link)
        self.check_refused(json.dumps({"ha_webhook_file": link}), "reviewer token file")

    def test_a_symlinked_webhook_file_is_refused(self):
        server = self.server()
        real = self.write_webhook_file(server.url + WEBHOOK_PATH + "\n", name="real-webhook")
        link = os.path.join(self.tmp, "webhook-link")
        os.symlink(real, link)
        self.check_refused(json.dumps({"ha_webhook_file": link}), "must not be a symlink")
        self.assertEqual(server.requests, [])

    def test_a_symlink_to_the_reviewer_token_is_refused(self):
        server = self.server()
        reviewer = self.reviewer_token()
        link = os.path.join(self.tmp, "sneaky-link")
        os.symlink(reviewer, link)
        self.check_refused(json.dumps({"ha_webhook_file": link}), "ha_webhook_file must not be")
        self.assertEqual(server.requests, [])

    def test_a_plain_webhook_file_still_works_next_to_a_reviewer_token(self):
        server = self.server()
        self.reviewer_token()
        self.write_ha_config(server.url)
        code, out, errout = self.cli("notify", "test")
        self.assertEqual(code, 0, errout)
        self.assertIn("ha: ok", out)

    def test_config_open_to_others_exits_2(self):
        self.write_ha_config("http://127.0.0.1:1", config_mode=0o644)
        code, out, errout = self.cli("notify", "test")
        self.assertEqual(code, 2)
        self.assertIn("chmod 600", errout)


class NotifyTestCommandTest(NotifyCase):
    def test_reports_every_channel(self):
        server = self.server()
        self.write_ha_config(server.url)
        with mock.patch.object(notify, "PLATFORM", "darwin"):
            code, out, errout = self.cli("notify", "test")
        self.assertEqual((code, errout), (0, ""))
        self.assertEqual(out.splitlines(), ["macos: ok", "linux: skipped", "ha: ok"])
        self.assertEqual(self.calls("osascript")[0][-1], notify.MSG_TEST)
        self.assertEqual(json.loads(server.requests[0]["body"]), {"event": "test"})

    def test_a_failed_channel_is_reported_and_exits_2(self):
        server = self.server(status=500)
        self.write_ha_config(server.url)
        with mock.patch.object(notify, "PLATFORM", "linux"):
            code, out, errout = self.cli("notify", "test")
        self.assertEqual(code, 2)
        self.assertEqual(out.splitlines(), ["macos: skipped", "linux: ok", "ha: failed"])

    def test_nothing_configured_is_all_skipped(self):
        with mock.patch.object(notify, "PLATFORM", "freebsd"):
            code, out, errout = self.cli("notify", "test")
        self.assertEqual((code, out.splitlines()), (0, ["macos: skipped", "linux: skipped", "ha: skipped"]))


if __name__ == "__main__":
    unittest.main()
