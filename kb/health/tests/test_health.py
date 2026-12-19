"""Tests for kb/health/health.py. Fake tools sit first on PATH; nothing here touches the real monitor dir."""
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))))
import kb_events  # noqa: E402
from health import health  # noqa: E402

SECRET_SLUG = "zz-fixture-slug"
SECRET_QUERY = "zz-fixture-query"
SECRET_PROJECT = "zz-fixture-project"
NOW = time.time()


def iso(offset_seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW + offset_seconds))


def write_exec(path, body):
    with open(path, "w") as handle:
        handle.write("#!/bin/bash\n" + body)
    os.chmod(path, 0o755)


STATUS_OK = """token: ok
token_days_left: 40
last_run: {last} ({result})
consecutive_failures: 0
auth_failed: no
failed_permanently: 0
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="health-test-")
        self.addCleanup(self.cleanup)
        self.home = os.path.join(self.tmp, "home")
        self.bin = os.path.join(self.tmp, "bin")
        self.fake = os.path.join(self.tmp, "fake")
        self.root = os.path.join(self.tmp, "root")
        self.log = os.path.join(self.tmp, "state", "mnemosyne", "monitor", "events.log")
        for path in (self.home, self.bin, self.fake, self.root, os.path.join(self.root, "kb"),
                     os.path.join(self.root, "adapters", "claude", "hooks"),
                     os.path.join(self.root, "adapters", "claude", "plugin", "hooks")):
            os.makedirs(path)
        self.hook_dir = os.path.join(self.root, "adapters", "claude", "hooks")
        self.write_hooks(["good.sh"])
        write_exec(os.path.join(self.hook_dir, "good.sh"), "exit 0\n")
        write_exec(os.path.join(self.hook_dir, "session.sh"), 'echo "mnemosyne root: $PWD"\n')
        write_exec(os.path.join(self.fake, "kb-learn"),
                   'd="$(dirname "$0")"\n'
                   'if [ "$1" = status ]; then cat "$d/status.txt" 2>/dev/null; exit "$(cat "$d/status.rc" 2>/dev/null || echo 0)"; fi\n'
                   'if [ "$1 $2" = "schedule status" ]; then cat "$d/schedule.txt" 2>/dev/null; exit "$(cat "$d/schedule.rc" 2>/dev/null || echo 0)"; fi\n'
                   "exit 9\n")
        write_exec(os.path.join(self.fake, "audit-kb.sh"),
                   'd="$(dirname "$0")"\ncat "$d/audit.txt"\nexit "$(cat "$d/audit.rc" 2>/dev/null || echo 0)"\n')
        write_exec(os.path.join(self.bin, "git"),
                   'd="' + self.fake + '"\n'
                   'case "$*" in\n'
                   '  *rev-list*) cat "$d/git-revlist.txt" 2>/dev/null; exit "$(cat "$d/git-revlist.rc" 2>/dev/null || echo 0)";;\n'
                   '  *status*) cat "$d/git-status.txt" 2>/dev/null;;\n'
                   '  *log*) cat "$d/git-log.txt" 2>/dev/null;;\n'
                   "esac\nexit 0\n")
        self.say("audit.txt", self.audit_text())
        # a stable link that resolves
        open(os.path.join(self.root, "kb", "search-kb.sh"), "w").close()
        os.makedirs(os.path.join(self.home, ".config", "mnemosyne"))
        os.symlink(self.root, os.path.join(self.home, ".config", "mnemosyne", "home"))
        self.env = {
            "HOME": self.home, "XDG_STATE_HOME": os.path.join(self.tmp, "state"), "KB_EVENTS_LOG": self.log,
            "PATH": self.bin + ":/usr/bin:/bin", "KB_HEALTH_ROOT": self.root,
            "KB_HEALTH_KB_LEARN": os.path.join(self.fake, "kb-learn"),
            "KB_HEALTH_AUDIT": os.path.join(self.fake, "audit-kb.sh"),
            "KB_HEALTH_SESSION_HOOK": os.path.join(self.hook_dir, "session.sh"),
            "KB_SEMANTIC_PYTHON": os.path.join(self.tmp, "no-such-python"),
        }

    def cleanup(self):
        for dirpath, dirnames, _ in os.walk(self.tmp):
            for name in dirnames:
                try:
                    os.chmod(os.path.join(dirpath, name), 0o700)
                except OSError:
                    pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def say(self, name, text):
        with open(os.path.join(self.fake, name), "w") as handle:
            handle.write(text)

    def audit_text(self, **counts):
        base = {"Stale entries marked": 0, "Prune candidates": 0, "Untagged evergreen entries (invisible)": 0,
                "Nested-schema entries (type)": 0, "Missing metadata (FAILS audit)": 0,
                "Long descriptions (> 300 chars, warning only)": 0, "Invalid critical: values (warning only)": 0,
                "Mandatory context over budget (warning only)": 0, "Duplicate slugs (FAILS audit)": 0,
                "Unfiled entries (warning only)": 0, "Misfiled entries (warning only)": 0}
        for key, value in counts.items():
            for label in base:
                if label.startswith(key):
                    base[label] = value
        return "noise: 5\n=== Summary ===\n  Scanned: a b\n" + "".join("  %s: %d\n" % item for item in base.items())

    def write_hooks(self, names):
        data = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": '"${CLAUDE_PLUGIN_ROOT}"/../hooks/' + n} for n in names]
                                                       + [{"type": "command", "command": "/bin/sh -c 'rex x'"}]}]}}
        with open(os.path.join(self.root, "adapters", "claude", "plugin", "hooks", "hooks.json"), "w") as handle:
            json.dump(data, handle)

    def rows(self, specs):
        os.makedirs(os.path.dirname(self.log), mode=0o700, exist_ok=True)
        with open(self.log, "a") as handle:
            for spec in specs:
                row = {"ts": iso(-60), "v": "1", "event": "push", "kind": "session", "actor": "hook", "harness": "claude",
                       "session": "s1", "agent": "main", "project": SECRET_PROJECT, "status": "ok", "ms": "5", "n": "1",
                       "slugs": SECRET_SLUG, "detail": SECRET_QUERY}
                row.update(spec)
                handle.write("\t".join(row[f] for f in kb_events.FIELDS) + "\n")

    def card(self, name, now=None):
        ctx = health._Ctx(self.env, now or NOW)
        ctx.rows, ctx.skipped = kb_events.read_events(days=None, environ=ctx.environ)
        level, reasons, figures = getattr(health, name)(ctx)
        return level, reasons, figures

    def status(self, last="never", result="ok", **overrides):
        fields = {"token": "ok", "token_days_left": "40", "last_run": last if last == "never" else "%s (%s)" % (last, result),
                  "consecutive_failures": "0", "auth_failed": "no", "failed_permanently": "0"}
        fields.update(overrides)
        self.say("status.txt", "".join("%s: %s\n" % item for item in fields.items()))


class HooksCard(Base):
    def test_ok(self):
        self.rows([{}, {}])
        level, reasons, figures = self.card("card_hooks")
        self.assertEqual(("ok", []), (level, reasons))
        self.assertEqual(1, figures["scripts_checked"])

    def test_neutral_without_events(self):
        self.assertEqual(("neutral", ["no-events"]), self.card("card_hooks")[:2])

    def test_script_missing_is_bad(self):
        self.write_hooks(["good.sh", "gone.sh"])
        level, reasons, figures = self.card("card_hooks")
        self.assertEqual("bad", level)
        self.assertIn("hook-script-missing", reasons)
        self.assertEqual(1, figures["scripts_missing"])

    def test_script_not_executable_is_bad(self):
        os.chmod(os.path.join(self.hook_dir, "good.sh"), 0o644)
        self.assertIn("hook-script-missing", self.card("card_hooks")[1])

    def test_hooks_json_invalid_is_bad(self):
        with open(os.path.join(self.root, "adapters", "claude", "plugin", "hooks", "hooks.json"), "w") as handle:
            handle.write("{nope")
        self.assertEqual(("bad", True), (self.card("card_hooks")[0], "hooks-json-invalid" in self.card("card_hooks")[1]))

    def test_stable_link_missing_is_warn(self):
        os.remove(os.path.join(self.home, ".config", "mnemosyne", "home"))
        self.rows([{}])
        self.assertEqual(("warn", ["stable-link-missing"]), self.card("card_hooks")[:2])

    def test_selftest_failure_is_bad(self):
        write_exec(os.path.join(self.hook_dir, "session.sh"), "echo other\n")
        self.assertIn("selftest-failed", self.card("card_hooks")[1])
        self.assertEqual("bad", self.card("card_hooks")[0])

    def test_selftest_slow_is_warn(self):
        self.rows([{}])
        with mock.patch.object(health, "SELFTEST_BUDGET_MS", -1):
            self.assertEqual(("warn", ["selftest-slow"]), self.card("card_hooks")[:2])

    def test_selftest_runs_in_scratch_dir(self):
        write_exec(os.path.join(self.hook_dir, "session.sh"), 'echo "mnemosyne root: x"\necho "$PWD" > "' + self.tmp + '/cwd"\n')
        ok, ms = health.selftest(self.env)
        self.assertTrue(ok)
        self.assertIsInstance(ms, int)
        with open(os.path.join(self.tmp, "cwd")) as handle:
            seen = handle.read().strip()
        self.assertNotEqual(os.path.realpath(os.getcwd()), os.path.realpath(seen))
        self.assertFalse(os.path.exists(seen))

    def test_selftest_env(self):
        write_exec(os.path.join(self.hook_dir, "session.sh"),
                   'echo "mnemosyne root: x"\necho "$KB_EVENTS|$KB_EVENT_ACTOR|${CLAUDE_ENV_FILE:-unset}" > "' + self.tmp + '/envseen"\n')
        self.env["CLAUDE_ENV_FILE"] = os.path.join(self.tmp, "should-not-be-used")
        self.assertTrue(health.selftest(self.env)[0])
        with open(os.path.join(self.tmp, "envseen")) as handle:
            self.assertEqual("off|monitor|unset", handle.read().strip())

    def test_selftest_deadline_is_capped(self):
        write_exec(os.path.join(self.hook_dir, "session.sh"),
                   'echo "mnemosyne root: x"\necho "${KB_HOOK_DEADLINE:-unset}" > "' + self.tmp + '/deadline"\n')
        seen = []
        for value in ("30", "5", "junk", None):
            self.env.pop("KB_HOOK_DEADLINE", None)
            if value is not None:
                self.env["KB_HOOK_DEADLINE"] = value
            self.assertTrue(health.selftest(self.env)[0])
            with open(os.path.join(self.tmp, "deadline")) as handle:
                seen.append(handle.read().strip())
        self.assertEqual(["8", "5", "8", "8"], seen)

    def test_push_failures_warn(self):
        self.rows([{}] * 9 + [{"status": "timeout"}] * 1)
        self.assertEqual(("warn", ["push-failures"]), self.card("card_hooks")[:2])

    def test_push_late_warn(self):
        self.rows([{}] * 7 + [{"status": "late"}] * 3)
        self.assertEqual(("warn", ["push-late"]), self.card("card_hooks")[:2])

    def test_failures_at_threshold_stay_ok(self):
        self.rows([{}] * 19 + [{"status": "error"}])
        self.assertEqual("ok", self.card("card_hooks")[0])

    def test_repush_never_counts_in_rates(self):
        self.rows([{}] * 10 + [{"kind": "repush", "status": "error"}] * 20 + [{"kind": "repush", "status": "late"}] * 20)
        self.assertEqual(("ok", []), self.card("card_hooks")[:2])

    def test_hook_error_rows_are_a_figure(self):
        self.rows([{}, {"event": "hook", "kind": "x.sh", "status": "error"}])
        self.assertEqual(1, self.card("card_hooks")[2]["hook_errors"])


class RecordingCard(Base):
    def test_absent_is_neutral(self):
        self.assertEqual(("neutral", ["log-absent"]), self.card("card_recording")[:2])

    def test_ok(self):
        self.rows([{}])
        os.chmod(os.path.dirname(self.log), 0o700)
        os.chmod(self.log, 0o600)
        level, reasons, figures = self.card("card_recording")
        self.assertEqual(("ok", []), (level, reasons))
        self.assertEqual(1, figures["rows_7d"])

    def test_open_modes_warn(self):
        self.rows([{}])
        os.chmod(os.path.dirname(self.log), 0o700)
        os.chmod(self.log, 0o644)
        self.assertEqual(("warn", ["log-mode-open"]), self.card("card_recording")[:2])

    def test_stale_warn(self):
        self.rows([{"ts": iso(-10 * 86400)}])
        os.chmod(os.path.dirname(self.log), 0o700)
        os.chmod(self.log, 0o600)
        self.assertEqual(("warn", ["log-stale"]), self.card("card_recording")[:2])

    @unittest.skipIf(os.geteuid() == 0, "root can write anywhere")
    def test_unwritable_dir_bad(self):
        self.rows([{}])
        os.chmod(os.path.dirname(self.log), 0o500)
        level, reasons, _ = self.card("card_recording")
        self.assertEqual("bad", level)
        self.assertIn("log-dir-unwritable", reasons)


class KbStoreCard(Base):
    def test_ok(self):
        level, reasons, figures = self.card("card_kb_store")
        self.assertEqual(("ok", []), (level, reasons))
        self.assertEqual(0, figures["unfiled"])
        self.assertNotIn("noise", figures)

    def test_warning_counts(self):
        self.say("audit.txt", self.audit_text(Unfiled=2))
        level, reasons, figures = self.card("card_kb_store")
        self.assertEqual(("warn", ["audit-warnings"]), (level, reasons))
        self.assertEqual(2, figures["unfiled"])

    def test_non_warning_counts_stay_ok(self):
        self.say("audit.txt", self.audit_text(Stale=3, Prune=1))
        self.assertEqual("ok", self.card("card_kb_store")[0])

    def test_exit_1_bad(self):
        self.say("audit.txt", self.audit_text(Missing=1))
        self.say("audit.rc", "1")
        self.assertEqual(("bad", ["audit-failed"]), self.card("card_kb_store")[:2])

    def test_unavailable_bad(self):
        self.env["KB_HEALTH_AUDIT"] = os.path.join(self.tmp, "absent.sh")
        self.assertEqual(("bad", ["audit-unavailable"]), self.card("card_kb_store")[:2])

    def test_other_exit_code_is_unavailable(self):
        self.say("audit.rc", "3")
        self.assertEqual(("bad", ["audit-unavailable"]), self.card("card_kb_store")[:2])


class IndexCard(Base):
    def make_index(self):
        for name in ("index.tsv", "index.db"):
            with open(os.path.join(self.root, "kb", name), "w") as handle:
                handle.write("x")
        os.makedirs(os.path.join(self.root, "kb", "private"), exist_ok=True)

    def fake_semantic(self, output, code=0):
        python = os.path.join(self.tmp, "semantic-python")
        write_exec(python, "cat <<'EOF'\n%sEOF\nexit %d\n" % (output, code))
        open(os.path.join(self.root, "kb", "kb_semantic.py"), "w").close()
        self.env["KB_SEMANTIC_PYTHON"] = python

    def test_absent_neutral(self):
        self.assertEqual(("neutral", ["index-absent"]), self.card("card_index")[:2])

    def test_present_without_semantic_is_ok_with_info(self):
        self.make_index()
        os.rmdir(os.path.join(self.root, "kb", "private"))
        level, reasons, _ = self.card("card_index")
        self.assertEqual("ok", level)
        self.assertEqual(["semantic-not-installed", "private-absent"], reasons)

    @unittest.skipIf(os.geteuid() == 0, "root reads anything")
    def test_unreadable_bad(self):
        self.make_index()
        os.chmod(os.path.join(self.root, "kb", "index.db"), 0)
        self.assertEqual("bad", self.card("card_index")[0])
        self.assertIn("index-unreadable", self.card("card_index")[1])

    def test_semantic_not_built_warn(self):
        self.make_index()
        self.fake_semantic("index: /x\nmodel: m\nnot built\n")
        self.assertEqual(("warn", ["semantic-not-built"]), self.card("card_index")[:2])

    def test_semantic_built_ok(self):
        self.make_index()
        self.fake_semantic("index: /x\nmodel: m\nentries: 3\npassages: 9\n")
        self.assertEqual(("ok", []), self.card("card_index")[:2])

    def test_semantic_status_failure_warn(self):
        self.make_index()
        self.fake_semantic("boom\n", 1)
        self.assertEqual(("warn", ["semantic-status-failed"]), self.card("card_index")[:2])

    def test_semantic_exit_3_is_not_installed_neutral(self):
        self.make_index()
        self.fake_semantic("boom\n", 3)
        self.assertEqual(("ok", ["semantic-not-installed"]), self.card("card_index")[:2])

    def test_private_dir_follows_env(self):
        self.make_index()
        os.rmdir(os.path.join(self.root, "kb", "private"))
        other = os.path.join(self.tmp, "other-private")
        os.makedirs(other)
        python = os.path.join(self.tmp, "semantic-python")
        write_exec(python, 'echo "$*" > "' + self.tmp + '/semargs"\necho "index: /x"\n')
        open(os.path.join(self.root, "kb", "kb_semantic.py"), "w").close()
        self.env["KB_SEMANTIC_PYTHON"] = python
        self.env["KB_PRIVATE_DIR"] = other
        level, reasons, _ = self.card("card_index")
        self.assertEqual(("ok", []), (level, reasons))
        with open(os.path.join(self.tmp, "semargs")) as handle:
            self.assertIn("--private-dir " + other, handle.read())


class ReviewerCards(Base):
    def run_card(self, **kw):
        self.status(**kw)
        return self.card("card_reviewer_run")

    def test_ok(self):
        self.assertEqual(("ok", []), self.run_card(last=iso(-3600))[:2])

    def test_running_is_ok(self):
        self.assertEqual("ok", self.run_card(last=iso(-60), result="running")[0])

    def test_unreadable_bad(self):
        self.say("status.txt", "garbage\n")
        self.assertEqual(("bad", ["reviewer-status-unreadable"]), self.card("card_reviewer_run")[:2])
        self.say("status.txt", STATUS_OK.format(last=iso(-60), result="ok"))
        self.say("status.rc", "2")
        self.assertEqual("bad", self.card("card_reviewer_run")[0])

    def test_missing_tool_is_unreadable(self):
        self.env["KB_HEALTH_KB_LEARN"] = os.path.join(self.tmp, "nope")
        self.assertEqual(("bad", ["reviewer-status-unreadable"]), self.card("card_reviewer_run")[:2])

    def test_no_token_wins_over_everything(self):
        self.status(last=iso(-30 * 86400), result="failed", token="no-token", consecutive_failures="9", auth_failed="yes (x)")
        self.assertEqual(("neutral", ["no-token"]), self.card("card_reviewer_run")[:2])

    def test_never_run_warn(self):
        self.assertEqual(("warn", ["reviewer-never-run"]), self.run_card()[:2])

    def test_failed_and_auth_failed_bad(self):
        self.assertEqual(("bad", ["reviewer-failed"]), self.run_card(last=iso(-60), result="failed")[:2])
        self.assertEqual(("bad", ["reviewer-auth-failed"]), self.run_card(last=iso(-60), result="auth-failed")[:2])
        self.assertEqual(("bad", ["reviewer-auth-failed"]), self.run_card(last=iso(-60), auth_failed="yes (replace the token file)")[:2])

    def test_caps_warn(self):
        for result in ("time-cap", "spend-cap", "busy", "interrupted"):
            self.assertEqual(("warn", ["reviewer-" + result]), self.run_card(last=iso(-60), result=result)[:2])

    def test_unknown_result_warn(self):
        self.assertEqual(("warn", ["reviewer-result-unknown"]), self.run_card(last=iso(-60), result="weird")[:2])
        self.assertEqual("unknown", self.card("card_reviewer_run")[2]["result"])

    def test_failure_counts(self):
        self.assertEqual(("warn", ["reviewer-failures"]), self.run_card(last=iso(-60), consecutive_failures="2")[:2])
        self.assertEqual(("bad", ["reviewer-failures-repeated"]), self.run_card(last=iso(-60), consecutive_failures="3")[:2])

    def test_failed_permanently_warn(self):
        self.assertEqual(("warn", ["reviewer-failed-permanently"]), self.run_card(last=iso(-60), failed_permanently="1")[:2])

    def test_age_rules(self):
        self.assertEqual(("warn", ["reviewer-overdue"]), self.run_card(last=iso(-37 * 3600))[:2])
        self.assertEqual("ok", self.run_card(last=iso(-35 * 3600))[0])
        self.assertEqual(("bad", ["reviewer-stale"]), self.run_card(last=iso(-8 * 86400))[:2])

    def test_token_card_levels(self):
        cases = (("ok", "ok", []), ("warn", "warn", ["token-expiring"]), ("no-meta", "warn", ["token-no-meta"]),
                 ("expired", "bad", ["token-expired"]), ("unreadable meta (bad json)", "bad", ["token-meta-unreadable"]),
                 ("no-token", "neutral", ["no-token"]))
        for token, level, reasons in cases:
            self.status(last=iso(-60), token=token)
            got = self.card("card_reviewer_token")
            self.assertEqual((level, reasons), got[:2], token)
        self.status(last=iso(-60), token="warn", token_days_left="3")
        self.assertEqual(3, self.card("card_reviewer_token")[2]["days_left"])

    def test_token_card_with_unreadable_status_is_neutral(self):
        self.assertEqual("neutral", self.card("card_reviewer_token")[0])


class ScheduleCard(Base):
    LAUNCHD = ("schedule_platform: macos (launchd agent)\nstable_path: /x (ok)\n"
               "job_file: /h/Library/LaunchAgents/x.plist (%s)\njob_loaded: %s\n")
    SYSTEMD = ("schedule_platform: linux (systemd user timer)\nstable_path: /x (ok)\n"
               "job_file: /h/x.service (installed)\njob_file: /h/x.timer (%s)\njob_enabled: %s\n")

    def sched(self, text):
        self.status(last=iso(-60))
        self.say("schedule.txt", text)
        return self.card("card_reviewer_schedule")

    def test_launchd_ok(self):
        level, reasons, figures = self.sched(self.LAUNCHD % ("installed", "yes"))
        self.assertEqual(("ok", [], "launchd"), (level, reasons, figures["platform"]))

    def test_launchd_not_loaded_warn(self):
        self.assertEqual(("warn", ["schedule-not-loaded"]), self.sched(self.LAUNCHD % ("installed", "no"))[:2])

    def test_launchd_file_missing_warn(self):
        self.assertEqual(("warn", ["schedule-not-loaded"]), self.sched(self.LAUNCHD % ("missing", "no"))[:2])

    def test_launchd_unknown_is_neutral(self):
        self.assertEqual("neutral", self.sched(self.LAUNCHD % ("installed", "unknown, launchctl not available"))[0])

    def test_systemd_ok(self):
        level, reasons, figures = self.sched(self.SYSTEMD % ("installed", "yes"))
        self.assertEqual(("ok", [], "systemd"), (level, reasons, figures["platform"]))

    def test_systemd_not_enabled_warn(self):
        self.assertEqual(("warn", ["schedule-not-loaded"]), self.sched(self.SYSTEMD % ("installed", "no"))[:2])

    def test_no_scheduler_neutral(self):
        self.assertEqual(("neutral", ["no-scheduler"]), self.sched("schedule_platform: none (no launchctl or systemctl)\n")[:2])

    def test_state_dir_warning_warn(self):
        text = self.LAUNCHD % ("installed", "yes") + "warning: this shell resolves other dirs than the job\n"
        self.assertEqual(("warn", ["state-dir-mismatch"]), self.sched(text)[:2])

    def test_env_keeps_state_vars_for_schedule_only(self):
        kb_learn = os.path.join(self.fake, "kb-learn")
        write_exec(kb_learn, 'echo "$1|${KB_LEARN_STATE:-}|${XDG_STATE_HOME:-}|${AGENT_EVALS_CONFIG_DIR:-}" >> "' + self.tmp + '/learnenv"\n'
                   'if [ "$1" = status ]; then cat "' + self.fake + '/status.txt"; fi\nexit 0\n')
        self.status(last=iso(-60))
        self.env["KB_LEARN_STATE"] = "/s"
        self.env["AGENT_EVALS_CONFIG_DIR"] = "/c"
        self.card("card_reviewer_schedule")
        with open(os.path.join(self.tmp, "learnenv")) as handle:
            lines = dict(line.strip().split("|", 1) for line in handle)
        self.assertEqual("/s|%s|/c" % self.env["XDG_STATE_HOME"], lines["schedule"])
        self.assertEqual("||", lines["status"])

    def test_no_token_neutral(self):
        self.status(last=iso(-60), token="no-token")
        self.say("schedule.txt", self.LAUNCHD % ("missing", "no"))
        self.assertEqual(("neutral", ["no-token"]), self.card("card_reviewer_schedule")[:2])

    def test_never_bad(self):
        for text in (self.LAUNCHD % ("foreign file, not ours", "no"), "junk\n"):
            self.assertNotEqual("bad", self.sched(text)[0])

    def test_unrunnable_is_neutral(self):
        self.status(last=iso(-60))
        self.say("schedule.rc", "2")
        self.assertEqual("neutral", self.card("card_reviewer_schedule")[0])


class BackupsCard(Base):
    def repo(self):
        os.makedirs(os.path.join(self.root, ".git"))

    def entry(self, age_days):
        path = os.path.join(self.root, "kb", "entries", "x.md")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        stamp = NOW - age_days * 86400
        os.utime(path, (stamp, stamp))

    def test_no_git_neutral(self):
        self.assertEqual(("neutral", ["backup-not-tracked"]), self.card("card_backups")[:2])

    def test_no_upstream_neutral(self):
        self.repo()
        self.say("git-revlist.rc", "128")
        self.assertEqual("neutral", self.card("card_backups")[0])

    def test_clean_ok(self):
        self.repo()
        self.say("git-revlist.txt", "0\n")
        self.assertEqual(("ok", []), self.card("card_backups")[:2])

    def test_old_uncommitted_entry_warn(self):
        self.repo()
        self.say("git-revlist.txt", "0\n")
        self.say("git-status.txt", "?? kb/entries/x.md\n")
        self.entry(5)
        self.assertEqual(("warn", ["backup-uncommitted"]), self.card("card_backups")[:2])

    def test_recent_uncommitted_ok(self):
        self.repo()
        self.say("git-revlist.txt", "0\n")
        self.say("git-status.txt", "?? kb/entries/x.md\n")
        self.entry(0.1)
        self.assertEqual("ok", self.card("card_backups")[0])

    def test_non_entry_changes_ignored_in_repo(self):
        self.repo()
        self.say("git-revlist.txt", "0\n")
        self.say("git-status.txt", " M other.txt\n")
        with open(os.path.join(self.root, "other.txt"), "w") as handle:
            handle.write("x")
        os.utime(os.path.join(self.root, "other.txt"), (NOW - 9 * 86400,) * 2)
        self.assertEqual("ok", self.card("card_backups")[0])

    def test_old_unpushed_warn_and_recent_ok(self):
        self.repo()
        self.say("git-revlist.txt", "2\n")
        self.say("git-log.txt", "%d\n" % (NOW - 5 * 86400))
        self.assertEqual(("warn", ["backup-unpushed"]), self.card("card_backups")[:2])
        self.say("git-log.txt", "%d\n" % (NOW - 3600))
        self.assertEqual("ok", self.card("card_backups")[0])

    def test_git_env_has_no_locks_or_prompts(self):
        self.repo()
        write_exec(os.path.join(self.bin, "git"),
                   'echo "$GIT_OPTIONAL_LOCKS|$GIT_TERMINAL_PROMPT" >> "' + self.tmp + '/gitenv"\nexit 0\n')
        self.card("card_backups")
        with open(os.path.join(self.tmp, "gitenv")) as handle:
            seen = set(line.strip() for line in handle)
        self.assertEqual({"0|0"}, seen)

    def test_private_store_follows_env(self):
        other = os.path.join(self.tmp, "other-private")
        os.makedirs(os.path.join(other, ".git"))
        self.env["KB_PRIVATE_DIR"] = other
        self.say("git-revlist.txt", "0\n")
        figures = self.card("card_backups")[2]
        self.assertEqual((1, 0), (figures["stores_checked"], figures["private_uncommitted_old"]))

    def test_private_store_counts_every_path(self):
        private = os.path.join(self.root, "kb", "private")
        os.makedirs(os.path.join(private, ".git"))
        self.say("git-revlist.txt", "0\n")
        self.say("git-status.txt", "?? rules/y.md\n")
        os.makedirs(os.path.join(private, "rules"))
        path = os.path.join(private, "rules", "y.md")
        open(path, "w").close()
        os.utime(path, (NOW - 9 * 86400,) * 2)
        self.assertEqual(("warn", ["backup-uncommitted"]), self.card("card_backups")[:2])


class Snapshot(Base):
    def test_card_error(self):
        def boom(ctx):
            raise RuntimeError("secret-exception-text")
        card = health.run_card("hooks", boom, health._Ctx(self.env, NOW))
        self.assertEqual(("bad", ["card-error"], {}), (card["level"], card["reasons"], card["figures"]))
        self.assertNotIn("secret-exception-text", json.dumps(card))

    def test_collect_survives_a_raising_card(self):
        with mock.patch.object(health, "card_recording", side_effect=ValueError("x")):
            snapshot = health.collect(self.env, NOW)
        self.assertEqual("card-error", snapshot["cards"][1]["reasons"][0])
        self.assertEqual("bad", snapshot["level"])

    def test_collect_shape_and_order(self):
        snapshot = health.collect(self.env, NOW)
        self.assertEqual(1, snapshot["version"])
        self.assertEqual(list(health.CARD_ORDER), [card["id"] for card in snapshot["cards"]])
        for card in snapshot["cards"]:
            self.assertIn(card["level"], health.LEVELS)
            self.assertEqual(health.TITLES[card["id"]], card["title"])
        self.assertEqual(health.worst(c["level"] for c in snapshot["cards"]), snapshot["level"])

    def test_worst(self):
        self.assertEqual("neutral", health.worst(["neutral", "neutral"]))
        self.assertEqual("ok", health.worst(["neutral", "ok"]))
        self.assertEqual("bad", health.worst(["warn", "bad", "ok"]))
        self.assertEqual("neutral", health.worst([]))

    def test_reason_text_covers_every_code(self):
        self.status(last=iso(-60), consecutive_failures="4", token="expired")
        snapshot = health.collect(self.env, NOW)
        for card in snapshot["cards"]:
            for code in card["reasons"]:
                self.assertIn(code, health.REASON_TEXT)

    def test_usage_excludes_other_actors_and_semantic_hits(self):
        search = {"event": "search", "kind": "fts", "actor": "agent", "status": "ok", "n": "3"}
        self.rows([
            search, dict(search, actor="cli"), dict(search, status="empty", n="0"),
            dict(search, actor="hook"), dict(search, actor="reviewer"), dict(search, actor="monitor"),
            dict(search, kind="semantic", n="0"), dict(search, kind="hybrid", n="0", status="ok"),
            {"event": "open", "kind": "full", "actor": "agent"}, {"event": "open", "kind": "full", "actor": "hook"},
        ])
        usage = health.collect(self.env, NOW)["usage"]
        self.assertEqual(5, usage["searches"])
        self.assertEqual({"fts": 3, "semantic": 1, "hybrid": 1}, usage["searches_by_kind"])
        self.assertEqual(2, usage["search_hits"])
        self.assertEqual(1, usage["search_empty"])
        self.assertEqual(1, usage["opens"])

    def test_old_rows_leave_the_window(self):
        self.rows([{"event": "search", "kind": "fts", "actor": "agent", "ts": iso(-9 * 86400)}])
        self.assertEqual(0, health.collect(self.env, NOW)["usage"]["searches"])

    def test_push_figures_and_repush(self):
        self.rows([{}, {"status": "late"}, {"status": "timeout"}, {"kind": "rule"}, {"kind": "action"},
                   {"kind": "repush", "status": "late"}, {"kind": "repush"}, {"event": "guard", "kind": "pr-merge"}])
        push = health.collect(self.env, NOW)["pushes"]
        self.assertEqual((3, 1, 1, 1), (push["session"], push["session_ok"], push["session_late"], push["session_timeout"]))
        self.assertEqual((1, 1, 1, 2), (push["rule"], push["action"], push["guard"], push["repush"]))

    def test_snapshot_holds_no_fixture_strings(self):
        self.rows([{}, {"event": "search", "kind": "fts", "actor": "agent", "n": "2"}, {"event": "open", "kind": "full", "actor": "cli"}])
        text = json.dumps(health.collect(self.env, NOW))
        for secret in (SECRET_SLUG, SECRET_QUERY, SECRET_PROJECT):
            self.assertNotIn(secret, text)

    def test_write_snapshot_modes_under_umask_022(self):
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        snapshot = health.collect(self.env, NOW)
        path = health.write_snapshot(snapshot, self.env)
        self.assertEqual(os.path.join(os.path.dirname(self.log), "health.json"), path)
        self.assertEqual(0o600, stat.S_IMODE(os.stat(path).st_mode))
        self.assertEqual(0o700, stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode))
        self.assertEqual([], [n for n in os.listdir(os.path.dirname(path)) if n.endswith(".tmp")])
        self.assertEqual(snapshot, health.load_snapshot(self.env))

    def test_write_snapshot_refuses_inside_clone(self):
        env = dict(self.env, KB_EVENTS_LOG=os.path.join(health._KB, "zz-never-created", "events.log"))
        self.assertIsNone(health.write_snapshot({"version": 1, "cards": []}, env))
        self.assertFalse(os.path.exists(os.path.join(health._KB, "zz-never-created")))

    def test_load_snapshot_rejects_bad_files(self):
        self.assertIsNone(health.load_snapshot(self.env))
        os.makedirs(os.path.dirname(self.log))
        path = os.path.join(os.path.dirname(self.log), "health.json")
        for text in ("{nope", "[]", json.dumps({"version": 2, "cards": []}), json.dumps({"version": 1})):
            with open(path, "w") as handle:
                handle.write(text)
            self.assertIsNone(health.load_snapshot(self.env), text)

    def test_snapshot_age(self):
        snapshot = health.collect(self.env, NOW)
        self.assertAlmostEqual(120, health.snapshot_age_seconds(snapshot, NOW + 120), delta=1.5)
        self.assertIsNone(health.snapshot_age_seconds({"generated": "junk"}, NOW))
        self.assertIsNone(health.snapshot_age_seconds({}, NOW))

    def test_monitor_dir(self):
        self.assertEqual(os.path.dirname(self.log), health.monitor_dir(self.env))

    def test_children_get_actor_monitor_and_no_state_overrides(self):
        write_exec(os.path.join(self.fake, "kb-learn"),
                   'echo "token: ok"\necho "last_run: never"\n'
                   'echo "${KB_EVENT_ACTOR}|${KB_LEARN_STATE:-x}|${XDG_STATE_HOME:-x}|${AGENT_EVALS_CONFIG_DIR:-x}" > "' + self.tmp + '/seen"\n')
        self.env.update({"KB_LEARN_STATE": "/s", "AGENT_EVALS_CONFIG_DIR": "/a"})
        self.card("card_reviewer_run")
        with open(os.path.join(self.tmp, "seen")) as handle:
            self.assertEqual("monitor|x|x|x", handle.read().strip())


class Text(Base):
    def snap(self, cards, level=None):
        return {"version": 1, "generated": iso(0), "level": level or health.worst(c["level"] for c in cards), "cards": cards,
                "usage": {"days": 7, "searches": 3, "searches_by_kind": {"fts": 3}, "search_hits": 2, "search_empty": 1, "opens": 0, "skipped_rows": 0},
                "pushes": {"days": 7, "session": 2, "repush": 4}}

    def card(self, cid, level, reasons):
        return {"id": cid, "title": health.TITLES[cid], "level": level, "reasons": reasons, "figures": {}}

    def test_line_empty_for_ok_and_neutral(self):
        self.assertEqual("", health.format_line(self.snap([self.card("hooks", "ok", [])])))
        self.assertEqual("", health.format_line(self.snap([self.card("hooks", "neutral", ["no-events"])])))
        self.assertEqual("", health.format_line({}))

    def test_line_for_warn(self):
        line = health.format_line(self.snap([self.card("hooks", "warn", ["push-late"])]))
        self.assertTrue(line.startswith("Mnemosyne: warn: Hooks (more than 20%"))
        self.assertTrue(line.endswith(" - run kb/mnemosyne status"))

    def test_line_limit_with_many_bad_cards(self):
        cards = [self.card(cid, "bad", ["card-error"]) for cid in health.CARD_ORDER]
        line = health.format_line(self.snap(cards))
        self.assertLessEqual(len(line), 200)
        self.assertTrue(line.startswith("Mnemosyne: bad: "))
        self.assertEqual(1, len(line.splitlines()))

    def test_line_limit_with_hostile_text(self):
        card = {"id": "x", "title": "T" * 500 + "\n\x1b[31m", "level": "bad", "reasons": ["Z" * 500], "figures": {}}
        line = health.format_line(self.snap([card]))
        self.assertLessEqual(len(line), 200)
        self.assertNotIn("\x1b", line)
        self.assertNotIn("\n", line)

    def test_unknown_code_shows_code(self):
        self.assertIn("brand-new-code", health.format_line(self.snap([self.card("hooks", "bad", ["brand-new-code"])])))

    def test_text(self):
        text = health.format_text(self.snap([self.card("hooks", "warn", ["push-late"]), self.card("recording", "ok", [])]))
        lines = text.splitlines()
        self.assertEqual("Mnemosyne: WARN", lines[0])
        self.assertTrue(lines[1].startswith("Hooks: warn - "))
        self.assertEqual("Recording: ok", lines[2])
        self.assertIn("Reinjections after compaction (7 d): 4", lines)

    def test_text_tolerates_empty_snapshot(self):
        self.assertTrue(health.format_text({}).startswith("Mnemosyne: NEUTRAL"))


if __name__ == "__main__":
    unittest.main()
