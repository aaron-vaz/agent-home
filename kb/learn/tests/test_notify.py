"""Tests for kb-learn notifications. Run: python3 -I kb/learn/tests/test_notify.py

Offline: fake osascript and notify-send first on PATH, and a Home Assistant stand-in HTTP server on 127.0.0.1.
Nothing here can reach a real notification centre or a real network.
"""
from __future__ import annotations

import http.server
import json
import os
import re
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

HA_TOKEN = "ha-bearer-value-0123456789"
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

    def write_ha_config(self, url, extra=None, token=HA_TOKEN, token_mode=0o600, config_mode=0o600):
        token_path = os.path.join(self.tmp, "ha-token")
        with open(token_path, "w") as fh:
            fh.write(token + "\n")
        os.chmod(token_path, token_mode)
        config = {"ha_url": url, "ha_token_file": token_path}
        config.update(extra or {})
        directory = os.path.join(self.home, ".config", "agent-home")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "notify.json")
        with open(path, "w") as fh:
            json.dump(config, fh)
        os.chmod(path, config_mode)
        return path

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
            results = notify.send(notify.expiry_message(7))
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
            results = notify.send(notify.MSG_REJECTED)
        self.assertEqual(results, {"macos": "skipped", "linux": "ok", "ha": "skipped"})
        self.assertEqual(self.calls("notify-send"), [["kb-learn", notify.MSG_REJECTED, ""]][:0] + [
            ["kb-learn", notify.MSG_REJECTED]])
        self.assertEqual(self.calls("osascript"), [])

    def test_a_missing_binary_is_skipped_not_failed(self):
        os.remove(os.path.join(self.bin, "notify-send"))
        with mock.patch.object(notify, "PLATFORM", "linux"), \
                mock.patch.dict(os.environ, {"PATH": self.bin}):
            self.assertEqual(notify.send("kb-learn: x")["linux"], "skipped")

    def test_a_failing_binary_is_failed_logged_by_name_and_never_raises(self):
        log = self.log()
        with mock.patch.object(notify, "PLATFORM", "darwin"), mock.patch.dict(os.environ, {"KBTEST_EXIT": "3"}):
            results = notify.send(notify.MSG_EXPIRED, log)
        self.assertEqual(results["macos"], "failed")
        self.assertRegex(self.log_text(), r"notify-macos-failed -\n$")

    def test_a_channel_that_raises_does_not_stop_the_others(self):
        log = self.log()
        with mock.patch.object(notify, "PLATFORM", "darwin"), \
                mock.patch.object(notify, "_send_macos", side_effect=RuntimeError("boom with secret-word")):
            results = notify.send("kb-learn: x", log)
        self.assertEqual(results["macos"], "failed")
        self.assertEqual(results["ha"], "skipped")
        self.assertNotIn("secret-word", self.log_text())

    def test_messages_are_fixed_templates_with_numbers_only(self):
        for text in (notify.MSG_REJECTED, notify.MSG_EXPIRED, notify.MSG_TEST, notify.expiry_message(0),
                     notify.expiry_message(1), notify.expiry_message(30)):
            self.assertRegex(text, FIXED)
        self.assertEqual(notify.expiry_message(1), "kb-learn: reviewer token expires in 1 day; run kb-learn token set")
        self.assertEqual(notify.expiry_message(7), "kb-learn: reviewer token expires in 7 days; run kb-learn token set")


class HomeAssistantTest(NotifyCase):
    def test_posts_the_fixed_payload_with_a_bearer_token(self):
        server = self.server()
        self.write_ha_config(server.url + "/")
        results = notify.send(notify.MSG_REJECTED)
        self.assertEqual(results["ha"], "ok")
        self.assertEqual(len(server.requests), 1)
        got = server.requests[0]
        self.assertEqual((got["method"], got["path"]), ("POST", "/api/services/notify/notify"))
        self.assertEqual(got["auth"], "Bearer " + HA_TOKEN)
        self.assertEqual(got["type"], "application/json")
        self.assertEqual(json.loads(got["body"]), {"message": notify.MSG_REJECTED, "title": "kb-learn"})

    def test_the_service_name_goes_into_the_path(self):
        server = self.server()
        self.write_ha_config(server.url, {"ha_notify_service": "mobile_app_phone"})
        notify.send("kb-learn: x")
        self.assertEqual(server.requests[0]["path"], "/api/services/notify/mobile_app_phone")

    def test_a_path_prefix_in_the_url_is_kept(self):
        server = self.server()
        self.write_ha_config(server.url + "/ha/")
        notify.send("kb-learn: x")
        self.assertEqual(server.requests[0]["path"], "/ha/api/services/notify/notify")

    def test_no_config_is_skipped_silently(self):
        self.assertEqual(notify.send("kb-learn: x")["ha"], "skipped")
        self.assertEqual(self.log_text(), "")

    def test_a_redirect_is_not_followed(self):
        server = self.server(redirect="/elsewhere")
        self.write_ha_config(server.url)
        log = self.log()
        results = notify.send("kb-learn: x", log)
        self.assertEqual(results["ha"], "failed")
        self.assertEqual([r["path"] for r in server.requests], ["/api/services/notify/notify"])
        self.assertIn("notify-ha-failed", self.log_text())

    def test_a_500_fails_without_raising(self):
        server = self.server(status=500)
        self.write_ha_config(server.url)
        self.assertEqual(notify.send("kb-learn: x", self.log())["ha"], "failed")
        self.assertEqual(len(server.requests), 1)

    def test_a_refused_connection_fails_without_raising(self):
        server = self.server()
        url = server.url
        server.close()
        self.write_ha_config(url)
        self.assertEqual(notify.send("kb-learn: x", self.log())["ha"], "failed")

    def test_a_slow_server_times_out(self):
        server = self.server(delay=2)
        self.write_ha_config(server.url)
        started = time.time()
        with mock.patch.object(notify, "TIMEOUT_SECONDS", 0.3):
            self.assertEqual(notify.send("kb-learn: x", self.log())["ha"], "failed")
        self.assertLess(time.time() - started, 1.5)

    def test_a_token_file_open_to_others_is_refused_and_nothing_is_sent(self):
        server = self.server()
        self.write_ha_config(server.url, token_mode=0o644)
        self.assertEqual(notify.send("kb-learn: x", self.log())["ha"], "failed")
        self.assertEqual(server.requests, [])

    def test_the_proxy_environment_is_ignored(self):
        server = self.server()
        self.write_ha_config(server.url)
        with mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9"}):
            self.assertEqual(notify.send("kb-learn: x")["ha"], "ok")

    def test_the_token_never_reaches_a_log_or_an_output(self):
        for status in (500, 200):
            server = self.server(status=status)
            self.write_ha_config(server.url)
            log = self.log()
            notify.send("kb-learn: x", log)
        self.write_ha_config("http://127.0.0.1:9", token_mode=0o666)
        notify.send("kb-learn: x", log)
        code, out, errout = self.cli("notify", "test")
        self.assertNotIn(HA_TOKEN, self.log_text() + out + errout)


class ConfigTest(NotifyCase):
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
        self.assertEqual(out, "")
        self.assertEqual(self.calls("osascript") + self.calls("notify-send"), [])

    def test_unknown_keys_exit_2(self):
        self.check_refused('{"ha_url": "http://127.0.0.1:1", "ha_token_file": "/x", "ha_tokn": "y"}', "unknown keys: ha_tokn")

    def test_duplicate_keys_and_bad_json_exit_2(self):
        self.check_refused('{"ha_url": "a", "ha_url": "b"}', "not valid JSON")
        self.check_refused("[1]", "not a JSON object")

    def test_url_must_be_http_or_https_without_credentials(self):
        for url in ("file:///etc/passwd", "ftp://127.0.0.1/", "http://user:pw@127.0.0.1/", "http:///x", "127.0.0.1:8123",
                    "http://127.0.0.1/?a=1"):
            self.check_refused(json.dumps({"ha_url": url, "ha_token_file": "/x"}), "ha_url")

    def test_service_and_token_file_are_checked(self):
        self.check_refused(json.dumps({"ha_url": "http://127.0.0.1:1", "ha_token_file": "/x", "ha_notify_service": "a/b"}),
                           "ha_notify_service")
        self.check_refused(json.dumps({"ha_url": "http://127.0.0.1:1", "ha_token_file": "rel/path"}), "absolute")
        self.check_refused(json.dumps({"ha_url": "http://127.0.0.1:1"}), "ha_token_file")

    def reviewer_token(self):
        os.makedirs(self.config_dir, exist_ok=True)
        path = os.path.join(self.config_dir, "claude-token")
        with open(path, "w") as fh:
            fh.write("reviewer-token-0123456789-invented\n")
        os.chmod(path, 0o600)
        return path

    def test_the_reviewer_token_file_is_refused_as_the_ha_token_file(self):
        server = self.server()
        path = self.reviewer_token()
        link_dir = os.path.join(self.tmp, "dir-link")
        os.symlink(self.config_dir, link_dir)
        for spelling in (path, os.path.join(self.config_dir, ".", "claude-token"),
                         os.path.join(self.config_dir, "..", os.path.basename(self.config_dir), "claude-token"),
                         os.path.join(link_dir, "claude-token")):
            self.check_refused(json.dumps({"ha_url": server.url, "ha_token_file": spelling}), "reviewer token file")
        self.assertEqual(server.requests, [])

    def test_a_symlinked_ha_token_file_is_refused(self):
        server = self.server()
        real = os.path.join(self.tmp, "real-ha-token")
        with open(real, "w") as fh:
            fh.write(HA_TOKEN + "\n")
        os.chmod(real, 0o600)
        link = os.path.join(self.tmp, "ha-token-link")
        os.symlink(real, link)
        self.check_refused(json.dumps({"ha_url": server.url, "ha_token_file": link}), "must not be a symlink")
        self.assertEqual(server.requests, [])

    def test_a_symlink_to_the_reviewer_token_is_refused(self):
        server = self.server()
        reviewer = self.reviewer_token()
        link = os.path.join(self.tmp, "sneaky-link")
        os.symlink(reviewer, link)
        self.check_refused(json.dumps({"ha_url": server.url, "ha_token_file": link}), "ha_token_file must not be")
        self.assertEqual(server.requests, [])

    def test_a_plain_ha_token_file_still_works(self):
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
        self.assertEqual(json.loads(server.requests[0]["body"])["message"], notify.MSG_TEST)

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
