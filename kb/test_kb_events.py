"""Tests for kb_events.py and its parity with kb-events.sh. Python 3.9, stdlib only."""
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import kb_events  # noqa: E402

KB_DIR = os.path.dirname(os.path.realpath(__file__))
LIB = os.path.join(KB_DIR, "kb-events.sh")
TS = "2026-01-02T03:04:05Z"
NO_ENV = ("KB_EVENT_ACTOR", "KB_SESSION_ID", "KB_LEARN_CHILD", "CLAUDECODE", "KB_EVENTS_TS", "KB_EVENTS", "XDG_STATE_HOME")


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.log = os.path.join(self.tmp, "mon", "events.log")
        self.env = {"PATH": os.environ.get("PATH", ""), "HOME": os.path.join(self.tmp, "home"),
                    "KB_EVENTS_LOG": self.log, "KB_EVENTS_TS": TS}

    def rec(self, *args, **kwargs):
        kwargs.setdefault("environ", self.env)
        kb_events.record(*args, **kwargs)

    def lines(self, path=None):
        with open(path or self.log, "rb") as handle:
            return handle.read().split(b"\n")[:-1]

    def row(self):
        lines = self.lines()
        self.assertEqual(1, len(lines))
        return lines[0].decode("utf-8").split("\t")


class RecordTests(Base):
    def test_defaults(self):
        # Given
        # setup in setUp
        # When
        self.rec("push", "session", "ok")
        # Then
        self.assertEqual([TS, "1", "push", "session", "cli", "-", "-", "-", "-", "ok", "0", "0", "-", "-"], self.row())

    def test_all_fields(self):
        # Given
        slugs = ["alpha-one", "beta-two:p"]
        # When
        self.rec("search", "fts", "empty", 12, 3, slugs, "detail text", "sess/ion-1234567890", "ag ent", "proj", "claude", "hook")
        # Then
        self.assertEqual([TS, "1", "search", "fts", "hook", "claude", "session-1234", "agent", "proj", "empty",
                          "12", "3", "alpha-one,beta-two:p", "detail text"], self.row())

    def test_control_characters_cannot_split_or_add_columns(self):
        # Given
        evil = "a\tb\rc\nd\x01e\x7ff"
        # When
        self.rec("hook", evil, "ok", evil, evil, evil, evil, evil, evil, evil, evil)
        # Then
        row = self.row()
        self.assertEqual(14, len(row))
        self.assertEqual("a b c d e f", row[3])
        self.assertEqual("a b c d e f", row[13])
        self.assertEqual("a,b,c,d,e,f", row[12])
        self.assertEqual("0", row[10])

    def test_unicode_separators_in_detail_do_not_split_rows(self):
        # Given
        detail = "a\x85b\u2028c\u2029d"
        # When
        self.rec("hook", "x", "ok", detail=detail)
        self.rec("hook", "y", "ok", detail=detail)
        rows, skipped = kb_events.read_events(environ=self.env)
        # Then
        self.assertEqual(2, len(rows))
        self.assertEqual(0, skipped)
        self.assertEqual(detail, rows[0]["detail"])

    def test_caps_and_cleaning(self):
        # Given
        slugs = ",".join("s%d" % i for i in range(60)) + ",bad/ch$ars:p,:p"
        # When
        self.rec("push", "rule", "ok", slugs=slugs, detail="x" * 200, session="s" * 30, agent="a" * 30)
        # Then
        row = self.row()
        self.assertEqual(120, len(row[13]))
        self.assertEqual(50, len(row[12].split(",")))
        self.assertEqual("s" * 12, row[6])
        self.assertEqual("a" * 12, row[7])
        # When
        os.remove(self.log)
        self.rec("push", "rule", "ok", slugs="a/b:p, c$d  e-f:p ::p")
        # Then
        self.assertEqual("ab:p,cd,e-f:p", self.row()[12])

    def test_numbers(self):
        # Given
        # When
        self.rec("hook", "x", "ok", "007", "-5")
        self.rec("hook", "x", "ok", "1.5", "9" * 19)
        # Then
        rows = [line.split(b"\t") for line in self.lines()]
        self.assertEqual([b"7", b"0"], rows[0][10:12])
        self.assertEqual([b"0", b"0"], rows[1][10:12])

    def test_actor_precedence(self):
        # Given
        cases = [
            ({}, None, "cli"),
            ({"KB_SESSION_ID": "s1"}, None, "agent"),
            ({"KB_SESSION_ID": "s1", "KB_LEARN_CHILD": ""}, None, "reviewer"),
            ({"KB_SESSION_ID": "s1", "KB_LEARN_CHILD": "1", "KB_EVENT_ACTOR": "monitor"}, None, "monitor"),
            ({"KB_SESSION_ID": "s1", "KB_EVENT_ACTOR": "bogus"}, None, "agent"),
            ({"KB_LEARN_CHILD": "", "KB_EVENT_ACTOR": "bogus"}, None, "reviewer"),
            ({"KB_EVENT_ACTOR": "monitor"}, "hook", "hook"),
        ]
        for extra, explicit, expected in cases:
            with self.subTest(extra=extra, explicit=explicit):
                if os.path.exists(self.log):
                    os.remove(self.log)
                env = dict(self.env, **extra)
                # When
                kb_events.record("hook", "x", "ok", actor=explicit, environ=env)
                # Then
                self.assertEqual(expected, self.row()[4])

    def test_harness_and_session_defaults(self):
        # Given
        env = dict(self.env, CLAUDECODE="1", KB_SESSION_ID="abc/def")
        # When
        kb_events.record("hook", "x", "ok", environ=env)
        # Then
        row = self.row()
        self.assertEqual("claude", row[5])
        self.assertEqual("abcdef", row[6])

    def test_invalid_enums_record_nothing(self):
        # Given
        # When
        self.rec("nope", "x", "ok")
        self.rec("push", "x", "nope")
        self.rec("push", "x", "ok", actor="nope")
        # Then
        self.assertFalse(os.path.exists(os.path.dirname(self.log)))

    def test_permissions_under_umask(self):
        for umask in (0o000, 0o022):
            with self.subTest(umask=oct(umask)):
                # Given
                shutil.rmtree(os.path.dirname(self.log), ignore_errors=True)
                old = os.umask(umask)
                try:
                    # When
                    self.rec("hook", "x", "ok")
                finally:
                    os.umask(old)
                # Then
                self.assertEqual(0o700, mode(os.path.dirname(self.log)))
                self.assertEqual(0o600, mode(self.log))

    def test_off_creates_nothing(self):
        # Given
        env = dict(self.env, KB_EVENTS="off")
        # When
        kb_events.record("hook", "x", "ok", environ=env)
        # Then
        self.assertFalse(os.path.exists(os.path.dirname(self.log)))

    def test_unwritable_log_is_silent(self):
        # Given
        blocker = os.path.join(self.tmp, "file")
        open(blocker, "w").close()
        readonly = os.path.join(self.tmp, "ro")
        os.mkdir(readonly, 0o500)
        out, err = StringIO(), StringIO()
        for path in (os.path.join(blocker, "events.log"), os.path.join(readonly, "sub", "events.log")):
            # When
            with redirect_stdout(out), redirect_stderr(err):
                kb_events.record("hook", "x", "ok", environ=dict(self.env, KB_EVENTS_LOG=path))
                kb_events.read_events(environ=dict(self.env, KB_EVENTS_LOG=path))
                kb_events.rotate(0, environ=dict(self.env, KB_EVENTS_LOG=path))
        os.chmod(readonly, 0o700)
        # Then
        self.assertEqual("", out.getvalue() + err.getvalue())

    def test_log_inside_clone_is_refused(self):
        # Given
        root = os.path.dirname(KB_DIR)
        path = os.path.join(root, "kb", "x-events-test", "events.log")
        link = os.path.join(self.tmp, "lnk")
        os.symlink(KB_DIR, link)
        for target in (path, os.path.join(link, "y-events-test", "events.log")):
            # When
            kb_events.record("hook", "x", "ok", environ=dict(self.env, KB_EVENTS_LOG=target))
            # Then
            self.assertFalse(os.path.exists(os.path.dirname(target)))
        rows, skipped = kb_events.read_events(environ=dict(self.env, KB_EVENTS_LOG=os.path.join(KB_DIR, "kb_events.py")))
        self.assertEqual(([], 0), (rows, skipped))


class PathTests(Base):
    def test_default_path(self):
        # Given
        home = os.path.join(self.tmp, "h")
        state = os.path.join(self.tmp, "state")
        default = os.path.join(home, ".local", "state", "mnemosyne", "monitor", "events.log")
        # When / Then
        self.assertEqual(default, kb_events.log_path({"HOME": home}))
        self.assertEqual(default, kb_events.log_path({"HOME": home, "XDG_STATE_HOME": ""}))
        self.assertEqual(os.path.join(state, "mnemosyne", "monitor", "events.log"),
                         kb_events.log_path({"HOME": home, "XDG_STATE_HOME": state}))
        # When
        kb_events.record("hook", "x", "ok", environ={"HOME": home, "XDG_STATE_HOME": state})
        # Then
        self.assertTrue(os.path.isfile(os.path.join(state, "mnemosyne", "monitor", "events.log")))
        self.assertFalse(os.path.exists(os.path.join(home, ".local")))


class ReadTests(Base):
    def write(self, lines):
        os.makedirs(os.path.dirname(self.log), exist_ok=True)
        with open(self.log, "wb") as handle:
            handle.write(b"\n".join(lines) + b"\n")

    @staticmethod
    def make(ts=TS, v="1", actor="agent", count=14, ms="5"):
        cols = [ts, v, "search", "fts", actor, "claude", "s", "main", "p", "ok", ms, "1", "a,b:p", "d"]
        return "\t".join((cols + ["x"] * 5)[:count]).encode()

    def test_skips_and_counts_bad_rows(self):
        # Given
        self.write([self.make(), b"garbage", self.make(count=13), self.make(count=15), self.make(v="2"),
                    self.make(ms="x"), self.make(actor="who"), b"", self.make(actor="cli")])
        # When
        rows, skipped = kb_events.read_events(environ=self.env)
        # Then
        self.assertEqual(2, len(rows))
        self.assertEqual(7, skipped)
        self.assertEqual({"ts": TS, "v": "1", "event": "search", "kind": "fts", "actor": "agent", "harness": "claude",
                          "session": "s", "agent": "main", "project": "p", "status": "ok", "ms": 5, "n": 1,
                          "slugs": ["a", "b:p"], "detail": "d"}, rows[0])

    def test_missing_file(self):
        # Given
        # setup in setUp
        # When
        result = kb_events.read_events(environ=self.env)
        # Then
        self.assertEqual(([], 0), result)

    def test_days_filter_and_rotated_files(self):
        # Given
        now = datetime.now(timezone.utc)
        recent = (now - timedelta(days=1)).strftime(kb_events.TS_FORMAT)
        old = (now - timedelta(days=40)).strftime(kb_events.TS_FORMAT)
        self.write([self.make(ts=old), self.make(ts=recent)])
        with open(self.log + ".1", "wb") as handle:
            handle.write(self.make(ts=recent) + b"\n")
        # When
        everything, _ = kb_events.read_events(environ=self.env)
        week, skipped = kb_events.read_events(days=7, environ=self.env)
        # Then
        self.assertEqual(3, len(everything))
        self.assertEqual(2, len(week))
        self.assertEqual(0, skipped)

    def test_usage_only_keeps_agent_and_cli(self):
        # Given
        rows = [{"actor": name} for name in ("agent", "cli", "hook", "reviewer", "monitor")]
        # When
        kept = kb_events.usage_only(rows)
        # Then
        self.assertEqual(["agent", "cli"], [row["actor"] for row in kept])


class RotateTests(Base):
    def fill(self, text):
        os.makedirs(os.path.dirname(self.log), exist_ok=True)
        with open(self.log, "w") as handle:
            handle.write(text)

    def test_shifts_and_drops_oldest(self):
        # Given
        self.fill("current-xxxxxxxx\n")
        for index, name in enumerate(("1", "2", "3")):
            with open(self.log + "." + name, "w") as handle:
                handle.write("old%s\n" % name)
        # When
        kb_events.rotate(max_bytes=10, environ=self.env)
        # Then
        self.assertFalse(os.path.exists(self.log))
        for name, expected in (("1", "current-xxxxxxxx\n"), ("2", "old1\n"), ("3", "old2\n")):
            with open(self.log + "." + name) as handle:
                self.assertEqual(expected, handle.read())
            self.assertEqual(0o600, mode(self.log + "." + name))

    def test_below_threshold_does_nothing(self):
        # Given
        self.fill("tiny\n")
        # When
        kb_events.rotate(max_bytes=1000, environ=self.env)
        # Then
        self.assertTrue(os.path.exists(self.log))
        self.assertFalse(os.path.exists(self.log + ".1"))

    def test_held_lock_returns_immediately(self):
        # Given
        import fcntl
        self.fill("current-xxxxxxxx\n")
        holder = os.open(self.log + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.addCleanup(os.close, holder)
        # When
        kb_events.rotate(max_bytes=10, environ=self.env)
        # Then
        self.assertTrue(os.path.exists(self.log))
        self.assertFalse(os.path.exists(self.log + ".1"))


def bash_binaries():
    found = []
    for candidate in ("/bin/bash", shutil.which("bash")):
        if candidate and os.path.realpath(candidate) not in [os.path.realpath(b) for b in found]:
            found.append(candidate)
    return found


class ParityTests(Base):
    CASES = [
        ("push", "session", "ok", "", "", "", "", "", "", "", "", ""),
        ("push", "session", "ok", "12", "3", "alpha-one,beta-two:p gamma", "detail text", "sess-1234567890123", "ag ent", "proj", "claude", "hook"),
        ("search", "fts", "empty", "007", "x", "a/b:p, c$d ::p", "tab\there\x01\x7f", "s/e", "main", "p\nq", "", "cli"),
        ("open", "full", "timeout", "5", "5", ",".join("s%d" % i for i in range(70)), "x" * 300, "", "", "", "-", ""),
        ("hook", "kb_x.sh", "skipped", "9" * 19, "-3", "   ", "100%s \\n", "", "", "", "", "reviewer"),
    ]

    def test_bash_and_python_rows_are_byte_identical(self):
        for binary in bash_binaries():
            for case in self.CASES:
                with self.subTest(bash=binary, case=case):
                    # Given
                    bash_log = os.path.join(self.tmp, "bash", "events.log")
                    py_log = os.path.join(self.tmp, "py", "events.log")
                    env = {k: v for k, v in self.env.items() if k not in ("KB_EVENTS_LOG",)}
                    for log in (bash_log, py_log):
                        shutil.rmtree(os.path.dirname(log), ignore_errors=True)
                    # When
                    subprocess.run([binary, "-c", '. "$1"; shift; kb_event "$@"', "x", LIB, *case],
                                   env=dict(env, KB_EVENTS_LOG=bash_log), check=True)
                    kb_events.record(case[0], case[1], case[2], case[3], case[4], case[5], case[6], case[7],
                                     case[8], case[9], case[10], case[11], environ=dict(env, KB_EVENTS_LOG=py_log))
                    # Then
                    with open(bash_log, "rb") as left, open(py_log, "rb") as right:
                        self.assertEqual(left.read(), right.read())


if __name__ == "__main__":
    unittest.main()
