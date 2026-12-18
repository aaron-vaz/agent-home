"""Tests for kb-learn schedule. Run: python3 -I kb/learn/tests/test_schedule.py

Offline: a fake launchctl and a fake systemctl (bash scripts that record their argv) are the only tools on PATH, HOME
is a temp dir, and KB_LEARN_TEST=1 lifts the "HOME must be the account's home" gate that keeps every other run from
loading a job. Nothing here can reach the real launchctl or systemctl.
"""
from __future__ import annotations

import configparser
import contextlib
import io
import os
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
LEARN = os.path.dirname(HERE)
sys.path.insert(0, LEARN)

import cli  # noqa: E402
import review  # noqa: E402
import run  # noqa: E402
import schedule  # noqa: E402

ORIGINAL_PATH = os.environ.get("PATH", "")
FAKE_TOOL = """#!/bin/bash
printf '%s\\n' "$*" >> "$FAKE_LOG"
for pattern in $FAKE_FAIL; do
  case "$*" in *"$pattern"*) exit 1 ;; esac
done
exit 0
"""
FOREIGN_PLIST = "<?xml version=\"1.0\"?>\n<plist version=\"1.0\"><dict/></plist>\n"
FOREIGN_UNIT = "[Service]\nExecStart=/bin/true\n"
XML_DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>'
LEGACY_LABEL = "dev.agent-home.kb-learn"  # legacy agent-home
LEGACY_SERVICE = "agent-home-kb-learn.service"  # legacy agent-home
LEGACY_TIMER = "agent-home-kb-learn.timer"  # legacy agent-home
LEGACY_PLIST = XML_DECLARATION + "\n<!-- managed by agent-home -->\n<plist version=\"1.0\"><dict/></plist>\n"  # legacy agent-home
LEGACY_UNIT = "# managed by agent-home\n[Service]\nExecStart=/bin/true\n"  # legacy agent-home
MANAGED_STALE_PLIST = XML_DECLARATION + "\n<!-- managed by mnemosyne -->\n<plist version=\"1.0\"><dict/></plist>\n"


class ScheduleCase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.clone = os.path.join(self.tmp, "clone-elsewhere")
        self.bin = os.path.join(self.tmp, "bin")
        self.log = os.path.join(self.tmp, "calls.log")
        os.makedirs(os.path.join(self.clone, "kb"))
        os.makedirs(os.path.join(self.home, ".config", "mnemosyne"))
        os.makedirs(self.bin)
        program = os.path.join(self.clone, "kb", "kb-learn")
        with open(program, "w") as fh:
            fh.write("#!/bin/sh\nexit 0\n")
        os.chmod(program, 0o755)
        os.symlink(self.clone, os.path.join(self.home, ".config", "mnemosyne", "home"))
        open(self.log, "w").close()
        env = {"HOME": self.home, "PATH": self.bin, "KB_LEARN_TEST": "1", "FAKE_LOG": self.log, "FAKE_FAIL": "",
               "KB_LEARN_STATE": os.path.join(self.tmp, "state")}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.stable_program = os.path.join(self.home, ".config", "mnemosyne", "home", "kb", "kb-learn")
        self.plist = os.path.join(self.home, "Library", "LaunchAgents", "dev.mnemosyne.kb-learn.plist")
        self.legacy_plist = os.path.join(self.home, "Library", "LaunchAgents", LEGACY_LABEL + ".plist")
        self.legacy_service = os.path.join(self.home, ".config", "systemd", "user", LEGACY_SERVICE)
        self.legacy_timer = os.path.join(self.home, ".config", "systemd", "user", LEGACY_TIMER)
        self.service = os.path.join(self.home, ".config", "systemd", "user", "mnemosyne-kb-learn.service")
        self.timer = os.path.join(self.home, ".config", "systemd", "user", "mnemosyne-kb-learn.timer")

    def fake(self, *names):
        for name in names:
            path = os.path.join(self.bin, name)
            with open(path, "w") as fh:
                fh.write(FAKE_TOOL)
            os.chmod(path, 0o755)

    def calls(self):
        with open(self.log) as fh:
            return [line.rstrip("\n") for line in fh]

    def clear_calls(self):
        open(self.log, "w").close()

    def invoke(self, func, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = func(*args)
        return rc, out.getvalue(), err.getvalue()

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)

    def read(self, path):
        with open(path, "rb") as fh:
            return fh.read()

    def mode(self, path):
        return stat.S_IMODE(os.stat(path).st_mode)

    def domain(self):
        return "gui/%d" % os.getuid()


class LaunchdTest(ScheduleCase):
    def setUp(self):
        super().setUp()
        self.fake("launchctl")

    def test_plist_content_and_load(self):
        rc, _, _ = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        with open(self.plist, "rb") as fh:
            data = plistlib.load(fh)
        self.assertEqual(data["Label"], "dev.mnemosyne.kb-learn")
        self.assertEqual(data["ProgramArguments"], [self.stable_program, "run", "--if-due"])
        self.assertIs(data["RunAtLoad"], True)
        self.assertEqual(data["StartCalendarInterval"], {"Minute": 0})
        self.assertNotIn("StartInterval", data)
        self.assertEqual(data["ThrottleInterval"], 600)
        self.assertEqual(data["ProcessType"], "Background")
        self.assertIs(data["LowPriorityIO"], True)
        self.assertEqual(data["Nice"], 15)
        self.assertEqual(data["WorkingDirectory"], self.home)
        self.assertEqual(data["EnvironmentVariables"]["HOME"], self.home)
        self.assertEqual(data["EnvironmentVariables"]["PATH"], ":".join(
            [self.home + "/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]))
        self.assertEqual(data["StandardOutPath"], "/dev/null")
        self.assertEqual(data["StandardErrorPath"], "/dev/null")
        lines = self.read(self.plist).decode().splitlines()
        self.assertTrue(lines[0].startswith("<?xml"))
        self.assertEqual(lines[1], "<!-- managed by mnemosyne -->")
        self.assertEqual(self.mode(self.plist), 0o644)
        self.assertEqual(self.calls(), ["bootout %s/dev.mnemosyne.kb-learn" % self.domain(),
                                        "bootstrap %s %s" % (self.domain(), self.plist)])

    def test_the_job_names_the_stable_path_and_never_the_clone(self):
        self.invoke(schedule.install, False)
        text = self.read(self.plist).decode()
        self.assertNotIn(self.clone, text)
        self.assertIn(self.stable_program, text)

    def test_plutil_lint(self):
        plutil = shutil.which("plutil", path=ORIGINAL_PATH)
        if plutil is None:
            self.skipTest("plutil not available")
        self.invoke(schedule.install, False)
        proc = subprocess.run([plutil, "-lint", self.plist], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_second_install_changes_nothing_and_does_not_reload(self):
        self.invoke(schedule.install, False)
        first = self.read(self.plist)
        self.clear_calls()
        rc, _, _ = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertEqual(self.read(self.plist), first)
        self.assertEqual(self.calls(), ["print %s/dev.mnemosyne.kb-learn" % self.domain()])

    def test_unchanged_file_that_is_not_loaded_is_loaded(self):
        self.invoke(schedule.install, False)
        self.clear_calls()
        os.environ["FAKE_FAIL"] = "print"
        rc, _, _ = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertEqual([c.split()[0] for c in self.calls()], ["print", "bootout", "bootstrap"])

    def test_a_changed_managed_file_is_rewritten_and_reloaded(self):
        self.put(self.plist, MANAGED_STALE_PLIST)
        os.chmod(self.plist, 0o600)
        rc, _, _ = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertEqual(plistlib.loads(self.read(self.plist))["Label"], "dev.mnemosyne.kb-learn")
        self.assertEqual(self.mode(self.plist), 0o644)
        self.assertEqual([c.split()[0] for c in self.calls()], ["bootout", "bootstrap"])

    def test_a_foreign_file_is_left_alone(self):
        self.put(self.plist, FOREIGN_PLIST)
        rc, out, err = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertEqual(self.read(self.plist).decode(), FOREIGN_PLIST)
        self.assertEqual(self.calls(), [])
        self.assertIn("WARN", err)
        self.assertIn("not managed by mnemosyne", err)

    def test_a_foreign_new_file_keeps_the_marked_legacy_job_loaded(self):
        self.put(self.plist, FOREIGN_PLIST)
        self.put(self.legacy_plist, LEGACY_PLIST)
        rc, _, err = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertEqual(self.read(self.plist).decode(), FOREIGN_PLIST)
        self.assertEqual(self.read(self.legacy_plist).decode(), LEGACY_PLIST)
        self.assertEqual(self.calls(), [])
        self.assertIn("WARN", err)

    def test_a_foreign_symlink_is_left_alone(self):
        target = os.path.join(self.tmp, "elsewhere.plist")
        self.put(target, "mine\n")
        os.makedirs(os.path.dirname(self.plist))
        os.symlink(target, self.plist)
        rc, _, err = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.islink(self.plist))
        self.assertEqual(self.read(target), b"mine\n")
        self.assertEqual(self.calls(), [])
        self.assertIn("WARN", err)

    def test_a_comment_that_only_mentions_the_marker_is_foreign(self):
        self.put(self.plist, "<plist><!-- not managed by mnemosyne, mine --></plist>\n")
        before = self.read(self.plist)
        self.invoke(schedule.install, False)
        self.invoke(schedule.uninstall, False)
        self.assertEqual(self.read(self.plist), before)
        self.assertEqual(self.calls(), [])

    def test_a_marker_anywhere_but_right_after_the_declaration_is_foreign(self):
        marker = "<!-- managed by mnemosyne -->"
        header = XML_DECLARATION + '\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        for text in (XML_DECLARATION + "\n" + header.splitlines()[1] + "\n" + marker + "\n<plist><dict/></plist>\n",
                     XML_DECLARATION + "\n<plist><dict/></plist>\n" + marker + "\n",
                     marker + "\n" + XML_DECLARATION + "\n<plist><dict/></plist>\n",
                     "\n" + XML_DECLARATION + "\n" + marker + "\n<plist><dict/></plist>\n",
                     XML_DECLARATION + "\n<!-- note: " + marker + " -->\n<plist><dict/></plist>\n",
                     XML_DECLARATION + "\n" + marker + " \n<plist><dict/></plist>\n"):
            self.put(self.plist, text)
            self.invoke(schedule.install, False)
            self.invoke(schedule.uninstall, False)
            self.assertEqual(self.read(self.plist).decode(), text)
        self.assertEqual(self.calls(), [])

    def test_a_directory_at_the_plist_path_is_foreign(self):
        os.makedirs(self.plist)
        rc, _, err = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.invoke(schedule.uninstall, False)
        self.assertTrue(os.path.isdir(self.plist))
        self.assertIn("not managed by mnemosyne", err)
        self.assertEqual(self.calls(), [])

    def test_a_symlink_to_a_marked_file_is_foreign(self):
        target = os.path.join(self.tmp, "elsewhere.plist")
        self.put(target, MANAGED_STALE_PLIST)
        os.makedirs(os.path.dirname(self.plist))
        os.symlink(target, self.plist)
        self.invoke(schedule.install, False)
        self.invoke(schedule.uninstall, False)
        self.assertTrue(os.path.islink(self.plist))
        self.assertEqual(self.read(target).decode(), MANAGED_STALE_PLIST)
        self.assertEqual(self.calls(), [])

    def test_uninstall_removes_only_a_marked_file(self):
        self.invoke(schedule.install, False)
        self.clear_calls()
        rc, _, _ = self.invoke(schedule.uninstall, False)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(self.plist))
        self.assertEqual(self.calls(), ["bootout %s/dev.mnemosyne.kb-learn" % self.domain()])

    def test_uninstall_leaves_a_foreign_file(self):
        self.put(self.plist, FOREIGN_PLIST)
        rc, _, err = self.invoke(schedule.uninstall, False)
        self.assertEqual(rc, 0)
        self.assertEqual(self.read(self.plist).decode(), FOREIGN_PLIST)
        self.assertEqual(self.calls(), [])
        self.assertIn("WARN", err)

    def test_uninstall_without_a_file_is_a_no_op(self):
        rc, out, _ = self.invoke(schedule.uninstall, False)
        self.assertEqual(rc, 0)
        self.assertEqual(self.calls(), [])
        self.assertIn("not installed", out)

    def test_dry_run_install_writes_and_calls_nothing(self):
        rc, out, _ = self.invoke(schedule.install, True)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(os.path.join(self.home, "Library")))
        self.assertEqual(self.calls(), [])
        self.assertIn(self.plist, out)
        self.assertIn("launchctl bootstrap", out)

    def test_dry_run_with_an_installed_job_calls_nothing(self):
        self.invoke(schedule.install, False)
        self.clear_calls()
        self.invoke(schedule.install, True)
        self.invoke(schedule.uninstall, True)
        self.assertEqual(self.calls(), [])
        self.assertTrue(os.path.exists(self.plist))

    def test_a_failed_bootstrap_is_reported(self):
        os.environ["FAKE_FAIL"] = "bootstrap"
        rc, _, err = self.invoke(schedule.install, False)
        self.assertEqual(rc, 2)
        self.assertIn("bootstrap failed", err)
        self.assertTrue(os.path.exists(self.plist))

    def test_a_missing_stable_path_refuses_before_writing(self):
        os.unlink(os.path.join(self.home, ".config", "mnemosyne", "home"))
        rc, _, err = self.invoke(schedule.install, False)
        self.assertEqual(rc, 2)
        self.assertIn("install.sh", err)
        self.assertFalse(os.path.exists(self.plist))
        self.assertEqual(self.calls(), [])

    def test_a_throwaway_home_writes_files_but_loads_nothing(self):
        del os.environ["KB_LEARN_TEST"]
        rc, out, _ = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(self.plist))
        self.assertEqual(self.calls(), [])
        self.assertIn("nothing loaded", out)
        rc, _, _ = self.invoke(schedule.install, False)
        self.assertEqual(self.calls(), [])
        rc, _, _ = self.invoke(schedule.uninstall, False)
        self.assertEqual(self.calls(), [])
        self.assertFalse(os.path.exists(self.plist))

    def test_a_marked_legacy_job_is_unloaded_removed_and_the_new_one_loaded_once(self):
        self.put(self.legacy_plist, LEGACY_PLIST)
        rc, _, _ = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(self.legacy_plist))
        self.assertTrue(os.path.exists(self.plist))
        self.assertEqual(self.calls(), ["bootout %s/%s" % (self.domain(), LEGACY_LABEL),
                                        "bootout %s/dev.mnemosyne.kb-learn" % self.domain(),
                                        "bootstrap %s %s" % (self.domain(), self.plist)])

    def test_a_second_install_makes_no_legacy_call(self):
        self.put(self.legacy_plist, LEGACY_PLIST)
        self.invoke(schedule.install, False)
        self.clear_calls()
        rc, _, _ = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertEqual(self.calls(), ["print %s/dev.mnemosyne.kb-learn" % self.domain()])

    def test_an_unmarked_legacy_file_is_left_with_a_warning(self):
        self.put(self.legacy_plist, FOREIGN_PLIST)
        rc, _, err = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertEqual(self.read(self.legacy_plist).decode(), FOREIGN_PLIST)
        self.assertIn("WARN", err)
        self.assertIn(self.legacy_plist, err)
        self.assertEqual([c.split()[0] for c in self.calls()], ["bootout", "bootstrap"])
        self.assertNotIn(LEGACY_LABEL, "".join(self.calls()))

    def test_no_legacy_file_changes_nothing_in_the_call_sequence(self):
        self.invoke(schedule.install, False)
        self.assertNotIn(LEGACY_LABEL, "".join(self.calls()))

    def test_dry_run_names_the_legacy_removal_and_runs_nothing(self):
        self.put(self.legacy_plist, LEGACY_PLIST)
        rc, out, _ = self.invoke(schedule.install, True)
        self.assertEqual(rc, 0)
        self.assertIn("would run launchctl bootout %s/%s" % (self.domain(), LEGACY_LABEL), out)
        self.assertIn("would remove " + self.legacy_plist, out)
        self.assertTrue(os.path.exists(self.legacy_plist))
        self.assertEqual(self.calls(), [])

    def test_uninstall_also_removes_a_marked_legacy_job(self):
        self.put(self.legacy_plist, LEGACY_PLIST)
        rc, _, _ = self.invoke(schedule.uninstall, False)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(self.legacy_plist))
        self.assertEqual(self.calls(), ["bootout %s/%s" % (self.domain(), LEGACY_LABEL)])

    def test_a_throwaway_home_removes_the_legacy_file_without_a_call(self):
        del os.environ["KB_LEARN_TEST"]
        self.put(self.legacy_plist, LEGACY_PLIST)
        self.invoke(schedule.install, False)
        self.assertFalse(os.path.exists(self.legacy_plist))
        self.assertEqual(self.calls(), [])

    def test_status_mentions_a_legacy_job(self):
        self.put(self.legacy_plist, LEGACY_PLIST)
        _, out, _ = self.invoke(schedule.status, lambda: [])
        self.assertIn("legacy_job_file: " + self.legacy_plist, out)

    def test_status(self):
        self.invoke(schedule.install, False)
        rc, out, _ = self.invoke(schedule.status, lambda: ["last_run: never"])
        self.assertEqual(rc, 0)
        self.assertIn("job_file: %s (installed)" % self.plist, out)
        self.assertIn("job_loaded: yes", out)
        self.assertIn("last_run: never", out)
        os.environ["FAKE_FAIL"] = "print"
        _, out, _ = self.invoke(schedule.status, lambda: [])
        self.assertIn("job_loaded: no", out)


class SystemdTest(ScheduleCase):
    def setUp(self):
        super().setUp()
        self.fake("systemctl")

    def test_unit_files_and_enable(self):
        rc, _, _ = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        for path in (self.service, self.timer):
            self.assertEqual(self.read(path).decode().splitlines()[0], "# managed by mnemosyne")
            self.assertEqual(self.mode(path), 0o644)
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        parser.optionxform = str
        parser.read(self.service)
        self.assertEqual(dict(parser["Service"]), {
            "Type": "oneshot", "ExecStart": self.stable_program + " run --if-due",
            "Environment": "PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin", "Nice": "15",
            "IOSchedulingClass": "idle", "TimeoutStartSec": "4200", "NoNewPrivileges": "yes"})
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        parser.optionxform = str
        parser.read(self.timer)
        self.assertEqual(dict(parser["Timer"]), {
            "OnStartupSec": "5min", "OnCalendar": "hourly", "Persistent": "true", "RandomizedDelaySec": "300"})
        self.assertEqual(parser["Install"]["WantedBy"], "timers.target")
        self.assertNotIn(self.clone, self.read(self.service).decode() + self.read(self.timer).decode())
        self.assertEqual(self.calls(), ["--user show-environment", "--user daemon-reload",
                                        "--user enable --now mnemosyne-kb-learn.timer"])

    def test_the_start_timeout_covers_the_longest_run_and_one_call_in_progress(self):
        longest_run = run.RUN_LIMITS["run_max_minutes"][2] * 60
        self.assertGreaterEqual(schedule.TIMEOUT_START_SECONDS, longest_run + review.RUNNER_TIMEOUT_SECONDS)
        self.assertEqual(schedule.TIMEOUT_START_SECONDS, 4200)

    def test_a_marker_that_is_not_the_first_line_is_foreign(self):
        for text in ("[Service]\n# managed by mnemosyne\nExecStart=/bin/true\n",
                     "\n# managed by mnemosyne\n[Service]\n", " # managed by mnemosyne\n[Service]\n"):
            self.put(self.service, text)
            self.put(self.timer, text)
            self.invoke(schedule.install, False)
            self.invoke(schedule.uninstall, False)
            self.assertEqual(self.read(self.service).decode(), text)
            self.assertEqual(self.read(self.timer).decode(), text)
        self.assertNotIn("--user enable --now mnemosyne-kb-learn.timer", self.calls())

    def test_a_symlink_or_a_directory_at_a_unit_path_is_foreign(self):
        target = os.path.join(self.tmp, "elsewhere.service")
        self.put(target, "# managed by mnemosyne\n[Service]\n")
        os.makedirs(os.path.dirname(self.service))
        os.symlink(target, self.service)
        os.makedirs(self.timer)
        rc, _, err = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.invoke(schedule.uninstall, False)
        self.assertTrue(os.path.islink(self.service))
        self.assertEqual(self.read(target), b"# managed by mnemosyne\n[Service]\n")
        self.assertTrue(os.path.isdir(self.timer))
        self.assertIn("not managed by mnemosyne", err)
        self.assertNotIn("--user enable --now mnemosyne-kb-learn.timer", self.calls())

    def test_systemd_analyze_verify(self):
        analyze = shutil.which("systemd-analyze", path=ORIGINAL_PATH)
        if analyze is None:
            self.skipTest("systemd-analyze not available")
        self.invoke(schedule.install, False)
        proc = subprocess.run([analyze, "--user", "verify", self.service, self.timer],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_second_install_changes_nothing_and_does_not_reload(self):
        self.invoke(schedule.install, False)
        first = (self.read(self.service), self.read(self.timer))
        self.clear_calls()
        rc, _, _ = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertEqual((self.read(self.service), self.read(self.timer)), first)
        self.assertEqual(self.calls(), ["--user show-environment", "--user is-enabled mnemosyne-kb-learn.timer"])

    def test_unchanged_files_with_a_disabled_timer_enable_it(self):
        self.invoke(schedule.install, False)
        self.clear_calls()
        os.environ["FAKE_FAIL"] = "is-enabled"
        self.invoke(schedule.install, False)
        self.assertEqual(self.calls()[-1], "--user enable --now mnemosyne-kb-learn.timer")
        self.assertNotIn("--user daemon-reload", self.calls())

    def test_an_unreachable_user_manager_skips_with_a_warning(self):
        os.environ["FAKE_FAIL"] = "show-environment"
        rc, _, err = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertIn("WARN", err)
        self.assertIn("no systemd user manager", err)
        self.assertFalse(os.path.exists(self.service))
        self.assertFalse(os.path.exists(self.timer))
        self.assertEqual(self.calls(), ["--user show-environment"])

    def test_a_foreign_unit_file_is_left_alone(self):
        self.put(self.service, FOREIGN_UNIT)
        rc, _, err = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertEqual(self.read(self.service).decode(), FOREIGN_UNIT)
        self.assertFalse(os.path.exists(self.timer))
        self.assertNotIn("--user enable --now mnemosyne-kb-learn.timer", self.calls())
        self.assertNotIn("--user daemon-reload", self.calls())
        self.assertIn("WARN", err)

    def test_a_foreign_new_unit_keeps_the_marked_legacy_units(self):
        self.put(self.service, FOREIGN_UNIT)
        self.put(self.legacy_service, LEGACY_UNIT)
        self.put(self.legacy_timer, LEGACY_UNIT)
        rc, _, err = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertEqual(self.read(self.legacy_service).decode(), LEGACY_UNIT)
        self.assertEqual(self.read(self.legacy_timer).decode(), LEGACY_UNIT)
        self.assertNotIn("--user disable --now " + LEGACY_TIMER, self.calls())
        self.assertIn("WARN", err)

    def test_a_foreign_timer_file_is_left_alone(self):
        self.put(self.timer, FOREIGN_UNIT)
        rc, _, _ = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertEqual(self.read(self.timer).decode(), FOREIGN_UNIT)
        self.assertFalse(os.path.exists(self.service))

    def test_uninstall_disables_then_removes_marked_files(self):
        self.invoke(schedule.install, False)
        self.clear_calls()
        rc, _, _ = self.invoke(schedule.uninstall, False)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(self.service))
        self.assertFalse(os.path.exists(self.timer))
        self.assertEqual(self.calls(), ["--user show-environment", "--user disable --now mnemosyne-kb-learn.timer",
                                        "--user daemon-reload"])

    def test_uninstall_leaves_foreign_files_and_does_not_touch_the_timer(self):
        self.put(self.service, FOREIGN_UNIT)
        self.put(self.timer, FOREIGN_UNIT)
        rc, _, err = self.invoke(schedule.uninstall, False)
        self.assertEqual(rc, 0)
        self.assertEqual(self.read(self.service).decode(), FOREIGN_UNIT)
        self.assertEqual(self.read(self.timer).decode(), FOREIGN_UNIT)
        self.assertEqual(self.calls(), [])
        self.assertIn("WARN", err)

    def test_dry_run_writes_and_calls_nothing(self):
        rc, out, _ = self.invoke(schedule.install, True)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".config", "systemd")))
        self.assertEqual(self.calls(), [])
        self.assertIn(self.timer, out)
        self.assertIn("systemctl --user enable --now mnemosyne-kb-learn.timer", out)

    def test_dry_run_uninstall_keeps_the_files(self):
        self.invoke(schedule.install, False)
        self.clear_calls()
        self.invoke(schedule.uninstall, True)
        self.assertEqual(self.calls(), [])
        self.assertTrue(os.path.exists(self.timer))

    def test_a_path_a_unit_file_cannot_carry_is_refused(self):
        spaced = os.path.join(self.tmp, "home with space")
        os.rename(self.home, spaced)
        os.environ["HOME"] = spaced
        rc, _, err = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertIn("cannot carry", err)
        self.assertEqual(self.calls(), [])

    def test_a_throwaway_home_writes_files_but_enables_nothing(self):
        del os.environ["KB_LEARN_TEST"]
        rc, out, _ = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(self.timer))
        self.assertEqual(self.calls(), [])
        self.assertIn("nothing loaded", out)

    def test_marked_legacy_units_are_disabled_removed_and_the_new_timer_enabled_once(self):
        self.put(self.legacy_service, LEGACY_UNIT)
        self.put(self.legacy_timer, LEGACY_UNIT)
        rc, _, _ = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(self.legacy_service))
        self.assertFalse(os.path.exists(self.legacy_timer))
        self.assertEqual(self.calls(), ["--user show-environment", "--user disable --now " + LEGACY_TIMER,
                                        "--user daemon-reload", "--user daemon-reload",
                                        "--user enable --now mnemosyne-kb-learn.timer"])

    def test_a_second_install_makes_no_legacy_call(self):
        self.put(self.legacy_timer, LEGACY_UNIT)
        self.invoke(schedule.install, False)
        self.clear_calls()
        self.invoke(schedule.install, False)
        self.assertEqual(self.calls(), ["--user show-environment", "--user is-enabled mnemosyne-kb-learn.timer"])

    def test_an_unmarked_legacy_unit_is_left_with_a_warning(self):
        self.put(self.legacy_service, FOREIGN_UNIT)
        self.put(self.legacy_timer, LEGACY_UNIT)
        rc, _, err = self.invoke(schedule.install, False)
        self.assertEqual(rc, 0)
        self.assertEqual(self.read(self.legacy_service).decode(), FOREIGN_UNIT)
        self.assertFalse(os.path.exists(self.legacy_timer))
        self.assertIn("WARN", err)
        self.assertIn(self.legacy_service, err)
        self.assertIn("--user enable --now mnemosyne-kb-learn.timer", self.calls())

    def test_dry_run_names_the_legacy_removal_and_runs_nothing(self):
        self.put(self.legacy_timer, LEGACY_UNIT)
        rc, out, _ = self.invoke(schedule.install, True)
        self.assertEqual(rc, 0)
        self.assertIn("systemctl --user disable --now " + LEGACY_TIMER, out)
        self.assertIn("would remove " + self.legacy_timer, out)
        self.assertTrue(os.path.exists(self.legacy_timer))
        self.assertEqual(self.calls(), [])

    def test_uninstall_also_removes_marked_legacy_units(self):
        self.put(self.legacy_service, LEGACY_UNIT)
        self.put(self.legacy_timer, LEGACY_UNIT)
        rc, _, _ = self.invoke(schedule.uninstall, False)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(self.legacy_service))
        self.assertFalse(os.path.exists(self.legacy_timer))
        self.assertEqual(self.calls(), ["--user show-environment", "--user disable --now " + LEGACY_TIMER,
                                        "--user daemon-reload"])

    def test_status_mentions_a_legacy_job(self):
        self.put(self.legacy_timer, LEGACY_UNIT)
        _, out, _ = self.invoke(schedule.status, lambda: [])
        self.assertIn("legacy_job_file: " + self.legacy_timer, out)

    def test_status(self):
        self.invoke(schedule.install, False)
        _, out, _ = self.invoke(schedule.status, lambda: [])
        self.assertIn("job_file: %s (installed)" % self.timer, out)
        self.assertIn("job_enabled: yes", out)


class NoToolTest(ScheduleCase):
    def test_no_launchctl_and_no_systemctl_is_a_clean_no_op(self):
        for func in (schedule.install, schedule.uninstall):
            rc, out, err = self.invoke(func, False)
            self.assertEqual(rc, 0)
            self.assertIn("neither launchctl nor systemctl", out)
            self.assertEqual(err, "")
        self.assertEqual(os.listdir(self.home), [".config"])
        self.assertEqual(self.calls(), [])
        rc, out, _ = self.invoke(schedule.status, lambda: [])
        self.assertEqual(rc, 0)
        self.assertIn("schedule_platform: none", out)


class CliTest(ScheduleCase):
    def test_schedule_through_the_cli(self):
        self.fake("launchctl")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["schedule", "install", "--dry-run"]), 0)
            self.assertEqual(cli.main(["schedule", "status"]), 0)
        self.assertIn("would write", out.getvalue())
        self.assertIn("last_run: never", out.getvalue())
        self.assertIn("token: no-token", out.getvalue())
        self.assertEqual(self.calls(), [])
        self.assertFalse(os.path.exists(self.plist))


class StateDirLinesTest(ScheduleCase):
    """schedule status says which dirs the job uses and which this shell resolves."""

    def setUp(self):
        super().setUp()
        self.fake("launchctl")
        for name in ("KB_LEARN_STATE", "XDG_STATE_HOME", "AGENT_EVALS_CONFIG_DIR"):
            os.environ.pop(name, None)
        self.default_state = os.path.join(os.path.realpath(self.home), ".local", "state", "mnemosyne", "learn")

    def status_out(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["schedule", "status"]), 0)
        return out.getvalue()

    def test_no_variable_prints_one_dir_and_no_warning(self):
        out = self.status_out()
        self.assertIn("state_dir_job: " + self.default_state, out)
        self.assertIn("state_dir_shell: " + self.default_state, out)
        self.assertNotIn("warning", out)

    def test_each_variable_that_moves_a_dir_warns(self):
        for name, value in (("KB_LEARN_STATE", os.path.join(self.tmp, "other-state")),
                            ("XDG_STATE_HOME", os.path.join(self.tmp, "xdg")),
                            ("AGENT_EVALS_CONFIG_DIR", os.path.join(self.tmp, "other-config"))):
            with mock.patch.dict(os.environ, {name: value}):
                out = self.status_out()
            self.assertIn("state_dir_job: " + self.default_state, out, name)
            self.assertIn("warning: this shell resolves other dirs than the scheduled job", out, name)
        with mock.patch.dict(os.environ, {"KB_LEARN_STATE": os.path.join(self.tmp, "other-state")}):
            out = self.status_out()
        self.assertIn("state_dir_shell: " + os.path.join(self.tmp, "other-state"), out)

    def test_a_variable_that_names_the_default_does_not_warn(self):
        with mock.patch.dict(os.environ, {"KB_LEARN_STATE": self.default_state}):
            self.assertNotIn("warning", self.status_out())


if __name__ == "__main__":
    unittest.main()
