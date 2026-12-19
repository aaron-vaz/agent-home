"""Tests for kb/health/cli.py and the kb/mnemosyne wrapper. Fakes sit first on PATH; the real monitor dir is never touched."""
import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))))
import kb_events  # noqa: E402
import health as health_package  # noqa: E402
from health import cli, health  # noqa: E402
from health.tests import test_health  # noqa: E402

KB_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
WRAPPER = os.path.join(KB_DIR, "mnemosyne")


def snapshot(level, cards=(), generated=None):
    return {"version": 1, "generated": generated or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "level": level, "cards": [dict(c) for c in cards],
            "usage": {"days": 7, "searches": 0, "searches_by_kind": {}, "search_hits": 0, "search_empty": 0, "opens": 0, "skipped_rows": 0},
            "pushes": {"days": 7, "session": 0, "session_ok": 0, "session_empty": 0, "session_late": 0, "session_timeout": 0,
                       "session_error": 0, "session_partial": 0, "session_skipped": 0, "rule": 0, "action": 0, "guard": 0, "repush": 0}}


def card(card_id, level, reasons=()):
    return {"id": card_id, "title": health.TITLES[card_id], "level": level, "reasons": list(reasons), "figures": {}}


class CliBase(test_health.Base):
    def setUp(self):
        super().setUp()
        self.monitor = os.path.dirname(self.log)
        self.opened = os.path.join(self.tmp, "opened.txt")
        for name in ("open", "xdg-open"):
            test_health.write_exec(os.path.join(self.bin, name), 'echo "%s $*" >> "%s"\n' % (name, self.opened))

    def run_cli(self, *argv, environ=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv), environ=self.env if environ is None else environ)
        return code, out.getvalue(), err.getvalue()

    def put_cache(self, snap):
        os.makedirs(self.monitor, mode=0o700, exist_ok=True)
        with open(os.path.join(self.monitor, "health.json"), "w") as handle:
            json.dump(snap, handle)

    def cache_path(self):
        return os.path.join(self.monitor, "health.json")


class StatusTests(CliBase):
    def test_status_text_collects_and_writes(self):
        # Given
        self.say("status.txt", test_health.STATUS_OK.format(last=test_health.iso(-3600), result="ok"))
        # When
        code, out, _ = self.run_cli("status")
        # Then
        self.assertEqual(0, code)
        self.assertTrue(out.startswith("Mnemosyne: "), out)
        self.assertIn(health.TITLES["hooks"], out)
        self.assertEqual(8, sum(1 for title in health.TITLES.values() if title in out))
        self.assertEqual(0o600, stat.S_IMODE(os.stat(self.cache_path()).st_mode))

    def test_status_json_is_the_snapshot(self):
        # Given
        snap = snapshot("ok", [card("hooks", "ok")])
        # When
        with mock.patch.object(health, "collect", return_value=snap):
            code, out, _ = self.run_cli("status", "--json")
        # Then
        self.assertEqual(0, code)
        self.assertEqual(snap, json.loads(out))
        self.assertEqual(snap, json.load(open(self.cache_path())))

    def test_check_exit_codes(self):
        for level, expected in (("ok", 0), ("neutral", 0), ("warn", 1), ("bad", 2)):
            with self.subTest(level=level):
                # Given
                snap = snapshot(level, [card("hooks", level, ["selftest-failed"])])
                # When
                with mock.patch.object(health, "collect", return_value=snap):
                    code, out, _ = self.run_cli("status", "--check")
                # Then
                self.assertEqual(expected, code)
                self.assertEqual("Mnemosyne: %s\n" % level.upper(), out)

    def test_check_with_real_collect_and_fakes(self):
        # Given
        self.say("status.txt", test_health.STATUS_OK.format(last=test_health.iso(-3600), result="ok"))
        os.remove(os.path.join(self.root, "adapters", "claude", "plugin", "hooks", "hooks.json"))
        # When
        code, out, _ = self.run_cli("status", "--check")
        # Then
        self.assertEqual(2, code)
        self.assertEqual("Mnemosyne: BAD\n", out)

    def test_status_write_refused_still_prints(self):
        # Given
        snap = snapshot("ok", [card("hooks", "ok")])
        # When
        with mock.patch.object(health, "collect", return_value=snap), mock.patch.object(health, "write_snapshot", return_value=None):
            code, out, err = self.run_cli("status")
        # Then
        self.assertEqual(0, code)
        self.assertIn("Mnemosyne: OK", out)
        self.assertIn("could not write", err)

    def test_status_flags_are_exclusive(self):
        with self.assertRaises(SystemExit) as raised, contextlib.redirect_stderr(io.StringIO()):
            cli.main(["status", "--json", "--check"], environ=self.env)
        self.assertEqual(2, raised.exception.code)


class LineTests(CliBase):
    def forbid_processes(self):
        stack = contextlib.ExitStack()
        for name in ("run", "Popen", "call", "check_output", "check_call"):
            stack.enter_context(mock.patch.object(subprocess, name, side_effect=AssertionError("subprocess in --line")))
        stack.enter_context(mock.patch.object(health, "collect", side_effect=AssertionError("collect in --line")))
        return stack

    def test_silent_when_cache_is_missing(self):
        with self.forbid_processes():
            code, out, err = self.run_cli("status", "--line")
        self.assertEqual((0, "", ""), (code, out, err))
        self.assertFalse(os.path.exists(self.monitor))

    def test_silent_for_ok_and_neutral(self):
        for level in ("ok", "neutral"):
            with self.subTest(level=level):
                self.put_cache(snapshot(level, [card("hooks", level)]))
                with self.forbid_processes():
                    code, out, _ = self.run_cli("status", "--line")
                self.assertEqual((0, ""), (code, out))

    def test_silent_for_corrupt_cache(self):
        for text in ("{not json", "[]", '{"version": 2, "cards": []}', ""):
            with self.subTest(text=text):
                os.makedirs(self.monitor, mode=0o700, exist_ok=True)
                with open(self.cache_path(), "w") as handle:
                    handle.write(text)
                with self.forbid_processes():
                    code, out, _ = self.run_cli("status", "--line")
                self.assertEqual((0, ""), (code, out))

    def test_one_short_line_for_warn_and_bad(self):
        for level in ("warn", "bad"):
            with self.subTest(level=level):
                # Given
                cards = [card(card_id, level, ["selftest-failed"]) for card_id in health.CARD_ORDER]
                self.put_cache(snapshot(level, cards))
                # When
                with self.forbid_processes():
                    code, out, _ = self.run_cli("status", "--line")
                # Then
                self.assertEqual(0, code)
                self.assertEqual(1, out.count("\n"))
                self.assertLessEqual(len(out.rstrip("\n")), 200)
                self.assertTrue(out.startswith("Mnemosyne: %s: " % level), out)
                self.assertIn("run kb/mnemosyne status", out)


class SnapshotTests(CliBase):
    def test_snapshot_writes_health_json_and_rotates(self):
        # Given
        snap = snapshot("ok", [card("hooks", "ok")])
        # When
        with mock.patch.object(health, "collect", return_value=snap), mock.patch.object(kb_events, "rotate") as rotate:
            code, out, _ = self.run_cli("snapshot")
        # Then
        self.assertEqual((0, ""), (code, out))
        rotate.assert_called_once()
        self.assertEqual(snap, json.load(open(self.cache_path())))
        self.assertEqual(0o600, stat.S_IMODE(os.stat(self.cache_path()).st_mode))
        self.assertEqual(0o600, stat.S_IMODE(os.stat(os.path.join(self.monitor, "health.lock")).st_mode))

    def test_lock_held_exits_zero_without_writing(self):
        import fcntl
        # Given
        os.makedirs(self.monitor, mode=0o700)
        holder = os.open(os.path.join(self.monitor, "health.lock"), os.O_WRONLY | os.O_CREAT, 0o600)
        self.addCleanup(os.close, holder)
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # When
        with mock.patch.object(health, "collect", side_effect=AssertionError("collected")) as collect, \
                mock.patch.object(kb_events, "rotate", side_effect=AssertionError("rotated")):
            code, _, _ = self.run_cli("snapshot")
        # Then
        self.assertEqual(0, code)
        collect.assert_not_called()
        self.assertFalse(os.path.exists(self.cache_path()))

    def test_lock_is_released_after_a_run(self):
        # Given
        with mock.patch.object(health, "collect", return_value=snapshot("ok")):
            self.run_cli("snapshot")
            os.remove(self.cache_path())
            # When
            code, _, _ = self.run_cli("snapshot")
        # Then
        self.assertEqual(0, code)
        self.assertTrue(os.path.exists(self.cache_path()))

    def test_if_stale_skips_a_fresh_snapshot(self):
        # Given
        fresh = snapshot("ok", [card("hooks", "ok")])
        self.put_cache(fresh)
        # When
        with mock.patch.object(health, "collect", side_effect=AssertionError("collected")):
            code, _, _ = self.run_cli("snapshot", "--if-stale")
        # Then
        self.assertEqual(0, code)
        self.assertEqual(fresh, json.load(open(self.cache_path())))

    def test_if_stale_refreshes_an_old_snapshot(self):
        # Given
        old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - health.SNAPSHOT_MAX_AGE_S - 60))
        self.put_cache(snapshot("ok", generated=old))
        new = snapshot("warn", [card("hooks", "warn", ["selftest-slow"])])
        # When
        with mock.patch.object(health, "collect", return_value=new):
            code, _, _ = self.run_cli("snapshot", "--if-stale")
        # Then
        self.assertEqual(0, code)
        self.assertEqual(new, json.load(open(self.cache_path())))

    def test_if_stale_refreshes_when_missing_or_corrupt(self):
        # Given
        os.makedirs(self.monitor, mode=0o700)
        with open(self.cache_path(), "w") as handle:
            handle.write("{broken")
        new = snapshot("ok")
        # When
        with mock.patch.object(health, "collect", return_value=new):
            code, _, _ = self.run_cli("snapshot", "--if-stale")
        # Then
        self.assertEqual(0, code)
        self.assertEqual(new, json.load(open(self.cache_path())))

    def test_snapshot_without_if_stale_always_refreshes(self):
        # Given
        self.put_cache(snapshot("ok"))
        new = snapshot("bad", [card("hooks", "bad", ["selftest-failed"])])
        # When
        with mock.patch.object(health, "collect", return_value=new):
            code, _, _ = self.run_cli("snapshot")
        # Then
        self.assertEqual((0, new), (code, json.load(open(self.cache_path()))))

    def test_snapshot_also_writes_report_html_from_the_same_snapshot(self):
        from health import html
        # Given
        snap = snapshot("warn", [card("hooks", "warn", ["selftest-slow"])])
        report = os.path.join(self.monitor, "report.html")
        # When
        with mock.patch.object(health, "collect", return_value=snap) as collect:
            code, out, err = self.run_cli("snapshot")
        # Then
        self.assertEqual((0, "", ""), (code, out, err))
        collect.assert_called_once()
        self.assertEqual(snap, json.load(open(self.cache_path())))
        self.assertEqual(html.render(snap), open(report).read())
        self.assertEqual(0o600, stat.S_IMODE(os.stat(report).st_mode))

    def test_if_stale_on_a_fresh_cache_leaves_report_html_alone(self):
        # Given
        self.put_cache(snapshot("ok", [card("hooks", "ok")]))
        report = os.path.join(self.monitor, "report.html")
        with open(report, "w") as handle:
            handle.write("old report")
        os.utime(report, (1000000000, 1000000000))
        # When
        with mock.patch.object(health, "collect", side_effect=AssertionError("collected")):
            code, _, _ = self.run_cli("snapshot", "--if-stale")
        # Then
        self.assertEqual(0, code)
        self.assertEqual("old report", open(report).read())
        self.assertEqual(1000000000, int(os.stat(report).st_mtime))

    def test_if_stale_on_an_old_cache_refreshes_report_html(self):
        from health import html
        # Given
        old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - health.SNAPSHOT_MAX_AGE_S - 60))
        self.put_cache(snapshot("ok", generated=old))
        new = snapshot("bad", [card("hooks", "bad", ["selftest-failed"])])
        # When
        with mock.patch.object(health, "collect", return_value=new):
            code, _, _ = self.run_cli("snapshot", "--if-stale")
        # Then
        self.assertEqual(0, code)
        self.assertEqual(html.render(new), open(os.path.join(self.monitor, "report.html")).read())

    def test_report_render_failure_does_not_change_the_snapshot_result(self):
        from health import html
        # Given
        snap = snapshot("ok", [card("hooks", "ok")])
        # When
        with mock.patch.object(health, "collect", return_value=snap), \
                mock.patch.object(html, "render", side_effect=ValueError("SECRET-DETAIL")):
            code, out, err = self.run_cli("snapshot")
        # Then
        self.assertEqual((0, "", ""), (code, out, err))
        self.assertEqual(snap, json.load(open(self.cache_path())))
        self.assertFalse(os.path.exists(os.path.join(self.monitor, "report.html")))

    def test_report_write_failure_does_not_change_the_snapshot_result(self):
        # Given
        snap = snapshot("ok", [card("hooks", "ok")])
        real = health.write_private_file

        def refuse_report(name, text, environ=None):
            if name == "report.html":
                raise OSError("denied")
            return real(name, text, environ)
        # When
        with mock.patch.object(health, "collect", return_value=snap), \
                mock.patch.object(health, "write_private_file", side_effect=refuse_report):
            code, out, err = self.run_cli("snapshot")
        # Then
        self.assertEqual((0, "", ""), (code, out, err))
        self.assertEqual(snap, json.load(open(self.cache_path())))
        self.assertFalse(os.path.exists(os.path.join(self.monitor, "report.html")))

    def test_inside_clone_is_refused(self):
        # Given
        inside = os.path.join(os.path.dirname(KB_DIR), "kb", "zz-never-created", "events.log")
        environ = dict(self.env, KB_EVENTS_LOG=inside)
        # When
        with mock.patch.object(health, "collect", side_effect=AssertionError("collected")):
            code, _, _ = self.run_cli("snapshot", environ=environ)
        # Then
        self.assertEqual(1, code)
        self.assertFalse(os.path.exists(os.path.dirname(inside)))


class SelftestTests(CliBase):
    def test_selftest_ok(self):
        code, out, _ = self.run_cli("selftest")
        self.assertEqual(0, code)
        self.assertRegex(out, r"^selftest: ok \d+ ms\n$")

    def test_selftest_failed(self):
        # Given
        test_health.write_exec(os.path.join(self.hook_dir, "session.sh"), "echo nope\n")
        # When
        code, out, _ = self.run_cli("selftest")
        # Then
        self.assertEqual((1, "selftest: failed\n"), (code, out))
        self.assertFalse(os.path.exists(self.cache_path()))


class ReportTests(CliBase):
    def setUp(self):
        super().setUp()
        stub = types.ModuleType("health.html")
        stub.render = lambda snap: "<!doctype html><p>stub %s</p>" % snap["level"]
        for patcher in (mock.patch.dict(sys.modules, {"health.html": stub}),
                        mock.patch.object(health_package, "html", stub, create=True),
                        mock.patch.object(health, "collect", return_value=snapshot("ok", [card("hooks", "ok")]))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.report = os.path.join(self.monitor, "report.html")

    def test_report_writes_private_file_and_prints_path(self):
        code, out, _ = self.run_cli("report")
        self.assertEqual((0, self.report + "\n"), (code, out))
        self.assertEqual("<!doctype html><p>stub ok</p>", open(self.report).read())
        self.assertEqual(0o600, stat.S_IMODE(os.stat(self.report).st_mode))
        self.assertTrue(os.path.exists(self.cache_path()))
        self.assertFalse(os.path.exists(self.opened))

    def test_open_on_macos_runs_open(self):
        with mock.patch.object(sys, "platform", "darwin"):
            code, out, _ = self.run_cli("report", "--open")
        self.assertEqual((0, self.report + "\n"), (code, out))
        self.assertEqual("open %s\n" % self.report, open(self.opened).read())

    def test_open_on_linux_with_display_runs_xdg_open(self):
        for key in ("DISPLAY", "WAYLAND_DISPLAY"):
            with self.subTest(key=key):
                if os.path.exists(self.opened):
                    os.remove(self.opened)
                with mock.patch.object(sys, "platform", "linux"):
                    code, _, _ = self.run_cli("report", "--open", environ=dict(self.env, **{key: ":0"}))
                self.assertEqual(0, code)
                self.assertEqual("xdg-open %s\n" % self.report, open(self.opened).read())

    def test_open_on_linux_headless_only_prints(self):
        with mock.patch.object(sys, "platform", "linux"):
            code, out, _ = self.run_cli("report", "--open")
        self.assertEqual((0, self.report + "\n"), (code, out))
        self.assertFalse(os.path.exists(self.opened))

    def test_choose_opener(self):
        path = "/x/report.html"
        bin_dir = self.bin
        base = {"PATH": bin_dir}
        self.assertEqual([os.path.join(bin_dir, "open"), path], cli.choose_opener(path, "darwin", base))
        self.assertEqual([os.path.join(bin_dir, "xdg-open"), path], cli.choose_opener(path, "linux", dict(base, DISPLAY=":1")))
        self.assertIsNone(cli.choose_opener(path, "linux", base))
        self.assertIsNone(cli.choose_opener(path, "linux", {"PATH": self.tmp, "DISPLAY": ":1"}))
        self.assertIsNone(cli.choose_opener(path, "darwin", {"PATH": self.tmp}))

    def test_opener_failure_is_not_printed(self):
        # Given
        test_health.write_exec(os.path.join(self.bin, "open"), "echo SECRET-DETAIL >&2\nexit 3\n")
        # When
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(subprocess, "run", side_effect=OSError("SECRET-DETAIL")):
            code, out, err = self.run_cli("report", "--open")
        # Then
        self.assertEqual(0, code)
        self.assertNotIn("SECRET-DETAIL", out + err)

    def test_opener_runs_with_fixed_argv_and_no_stdin(self):
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(subprocess, "run") as run:
            self.run_cli("report", "--open")
        args, kwargs = run.call_args
        self.assertEqual([os.path.join(self.bin, "open"), self.report], args[0])
        self.assertEqual(subprocess.DEVNULL, kwargs["stdin"])
        self.assertEqual(10, kwargs["timeout"])
        self.assertFalse(kwargs.get("shell", False))

    def test_render_failure_returns_one_without_text(self):
        with mock.patch.object(health_package.html, "render", side_effect=ValueError("SECRET-DETAIL")):
            code, out, err = self.run_cli("report")
        self.assertEqual((1, ""), (code, out))
        self.assertNotIn("SECRET-DETAIL", err)
        self.assertFalse(os.path.exists(self.report))

    def test_write_refused_returns_one(self):
        with mock.patch.object(health, "write_private_file", return_value=None):
            code, out, _ = self.run_cli("report")
        self.assertEqual((1, ""), (code, out))


class WrapperTests(CliBase):
    def wrapper(self):
        link_dir = os.path.join(self.tmp, "links")
        os.makedirs(link_dir)
        link = os.path.join(link_dir, "mnemosyne")
        os.symlink(WRAPPER, link)
        return link

    def invoke(self, *argv):
        env = dict(self.env, KB_HEALTH_PYTHON=sys.executable, PYTHONDONTWRITEBYTECODE="1")
        done = subprocess.run([self.wrapper()] + list(argv), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=60, check=False)
        return done.returncode, done.stdout.decode(), done.stderr.decode()

    def test_wrapper_is_executable(self):
        self.assertTrue(os.access(WRAPPER, os.X_OK))

    def test_line_on_empty_cache_prints_nothing_through_a_symlink(self):
        code, out, err = self.invoke("status", "--line")
        self.assertEqual((0, "", ""), (code, out, err))
        self.assertFalse(os.path.exists(self.monitor))

    def test_line_prints_for_a_bad_cache_through_a_symlink(self):
        self.put_cache(snapshot("bad", [card("hooks", "bad", ["selftest-failed"])]))
        code, out, _ = self.invoke("status", "--line")
        self.assertEqual(0, code)
        self.assertTrue(out.startswith("Mnemosyne: bad: "), out)

    def test_selftest_through_a_symlink(self):
        code, out, _ = self.invoke("selftest")
        self.assertEqual(0, code)
        self.assertTrue(out.startswith("selftest: ok "), out)

    def test_wrapper_writes_no_bytecode(self):
        self.invoke("status", "--line")
        self.assertFalse(os.path.exists(os.path.join(KB_DIR, "health", "__pycache__")) and
                         any(n.startswith("cli.") for n in os.listdir(os.path.join(KB_DIR, "health", "__pycache__"))))


if __name__ == "__main__":
    unittest.main()
