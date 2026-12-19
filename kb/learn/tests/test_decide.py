"""Tests for kb-learn review: list, show, accept, reject. Run: python3 -I kb/learn/tests/test_decide.py

Everything runs in a fake HOME with a temp state dir and a temp KB root. The public path needs a terminal, so
those tests run the CLI in a pty.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import select
import shutil
import stat
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
LEARN = os.path.dirname(HERE)
sys.path.insert(0, LEARN)
sys.path.insert(0, HERE)

import cli  # noqa: E402
import decide  # noqa: E402
import review  # noqa: E402
from test_review import (  # noqa: E402
    QUOTE_ONE, SESSION, SESSION_URL, FakeRunner, ReviewCase, entry_text, proposal)

CLI_PATH = os.path.join(LEARN, "cli.py")
KB_SCRIPT = os.path.join(os.path.dirname(LEARN), "search-kb.sh")
KB_AUDIT = os.path.join(os.path.dirname(LEARN), "audit-kb.sh")
ID = SESSION[:8] + "-1"
SLUG = "run-formatter-before-commit"
DAY = "2026-03-04"
EOF = "\x04"


class DecideCase(ReviewCase):
    def setUp(self):
        super().setUp()
        self.index_session()

    def stage(self, *proposals):
        runner, code, out, errout = self.propose(list(proposals) or [proposal()], "--force")
        self.assertEqual(code, 0, errout)

    def staged_path(self, number=1):
        return os.path.join(self.state, "proposals", SESSION, "%d.json" % number)

    def edit_staged(self, number=1, **changes):
        with open(self.staged_path(number), encoding="utf-8") as fh:
            data = json.load(fh)
        data.update(changes)
        with open(self.staged_path(number), "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def add_entry(self, store, slug, folder="rules", text=None):
        directory = os.path.join(self.kb, "entries" if store == "public" else "private", folder)
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, slug + ".md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text or entry_text(slug, "An existing rule about " + slug))
        return path

    def entry_path(self, store, slug=SLUG):
        return os.path.join(self.kb, "entries" if store == "public" else "private", "rules", slug + ".md")

    def review(self, *argv):
        with mock.patch("sys.stdin", io.StringIO("")):
            return self.cli("review", *argv)

    def read(self, path):
        with open(path, "rb") as fh:
            return fh.read()

    def kb_files(self):
        found = []
        for base, _, names in os.walk(self.kb):
            found += [os.path.join(base, n) for n in names]
        return sorted(found)

    def decisions(self):
        with open(os.path.join(self.state, "decisions.json"), encoding="utf-8") as fh:
            return json.load(fh)["decisions"]

    def rejected(self):
        with open(os.path.join(self.state, "rejected.json"), encoding="utf-8") as fh:
            return json.load(fh)["rejected"]

    def child_env(self):
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def run_pty(self, argv, answer, deadline=60):
        """Run the CLI with a terminal on stdin and stdout; type answer (or send EOF) when the prompt appears."""
        master, slave = os.openpty()
        proc = subprocess.Popen([sys.executable, "-I", CLI_PATH] + list(argv), stdin=slave, stdout=slave,
                                stderr=slave, close_fds=True, env=self.child_env(), start_new_session=True)
        os.close(slave)
        buffer, sent = b"", False
        end = time.monotonic() + deadline
        try:
            while time.monotonic() < end:
                ready, _, _ = select.select([master], [], [], 0.5)
                if not ready:
                    if proc.poll() is not None:
                        break
                    continue
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                buffer += chunk
                if answer is not None and not sent and b"[y/N]" in buffer:
                    os.write(master, answer.encode() + (b"" if answer is EOF else b"\n"))
                    sent = True
            else:
                proc.kill()
                self.fail("pty run timed out")
            code = proc.wait()
        finally:
            os.close(master)
        return code, buffer.decode("utf-8", "replace")

    def run_piped(self, argv, stdin_text):
        """Run the CLI with pipes, no terminal."""
        proc = subprocess.run([sys.executable, "-I", CLI_PATH] + list(argv), input=stdin_text.encode(),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=self.child_env(), timeout=60)
        return proc.returncode, proc.stdout.decode("utf-8", "replace")


class ListShowTest(DecideCase):
    def test_list_prints_one_row_with_the_id_and_flags(self):
        self.stage(proposal(), proposal(slug="stop-restating-code", title="Stop restating the code",
                                         evidence=[{"turn": 3, "quote": "stop adding comments that restate the code"}]))
        code, out, errout = self.review("list")
        self.assertEqual(code, 0, errout)
        self.assertIn(ID, out)
        self.assertIn(SESSION[:8] + "-2", out)
        self.assertIn("feedback  new  private  " + SLUG, out)
        self.assertIn("Run the formatter before each commit", out)
        self.assertEqual(self.cli("review")[1], out)

    def test_list_shows_the_flags(self):
        self.add_entry("private", "existing-comment-rule",
                       text=entry_text("existing-comment-rule", "Stop adding comments that restate the code now"))
        self.stage(proposal(description="Stop adding comments that restate the code now",
                            slug="comments-restate-code", title="Unrelated heading text here"))
        out = self.review("list")[1]
        self.assertIn("update", out)
        self.assertIn("dup_suspect", out)
        self.assertIn("dedupe_note=description_overlap", out)

    def test_list_json(self):
        self.stage()
        code, out, _ = self.review("list", "--json")
        self.assertEqual(code, 0)
        envelope = json.loads(out)
        self.assertEqual(sorted(envelope), ["filtered", "items"])
        self.assertEqual(envelope["filtered"], 0)
        rows = envelope["items"]
        self.assertEqual(rows[0]["id"], ID)
        self.assertEqual(sorted(rows[0]), ["dedupe_note", "dup_suspect", "id", "judge_leak", "kind", "leak_flag",
                                           "reason", "ref_slug", "slug", "suggested_store", "title", "type",
                                           "verdict"])
        self.assertEqual(json.loads(self.review("--json")[1]), envelope)
        self.assertEqual(json.loads(self.review("--json", "list")[1]), envelope)

    def test_an_empty_list_says_so_and_exits_0(self):
        code, out, _ = self.review("list")
        self.assertEqual((code, out.strip()), (0, "no proposals"))
        self.assertEqual(json.loads(self.review("list", "--json")[1]), {"items": [], "filtered": 0})

    def test_no_state_dir_is_an_empty_list_and_is_not_created(self):
        shutil.rmtree(self.state)
        code, out, _ = self.review("list")
        self.assertEqual((code, out.strip()), (0, "no proposals"))
        self.assertFalse(os.path.exists(self.state))

    def test_show_prints_the_text_and_the_evidence_with_turn_numbers(self):
        self.stage()
        code, out, _ = self.review("show", ID)
        self.assertEqual(code, 0)
        self.assertIn("The person fixed formatting by hand several times.", out)
        self.assertIn("Run the formatter and stage its changes before each commit.", out)
        self.assertIn("turn 1 (idx 0): " + QUOTE_ONE, out)

    def test_show_names_the_existing_entry_of_an_update(self):
        self.add_entry("private", SLUG)
        self.stage()
        out = self.review("show", ID)[1]
        self.assertIn("kind: update", out)
        self.assertIn("existing entry: " + SLUG, out)

    def test_output_is_cleaned_of_control_characters(self):
        self.stage()
        with open(self.staged_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        data["title"] = "title" + chr(27) + "[31m red" + chr(7) + "\ttabbed"
        data["why"] = "why" + chr(27) + "]0;owned" + chr(7) + " text"
        data["evidence"][0]["quote"] = "quote" + chr(27) + "[2J" + chr(1) + " text"
        with open(self.staged_path(), "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        with mock.patch.object(decide, "validate_staged", lambda record, folder: dict(record)):
            for argv in (("list",), ("list", "--json"), ("show", ID)):
                code, out, errout = self.review(*argv)
                self.assertEqual(code, 0, errout)
                for ch in (chr(27), chr(7), chr(1)):
                    self.assertNotIn(ch, out)
                self.assertIn("title", out)
        self.assertNotIn(chr(27), self.review("show", "no" + chr(27) + "[31mid")[2])

    def test_an_unknown_id_exits_1(self):
        self.stage()
        for command in ("show", "accept", "reject"):
            code, _, errout = self.review(command, "zzzz0000-9")
            self.assertEqual(code, 1, command)
            self.assertIn("no pending proposal", errout)
        self.assertEqual(self.review("accept")[0], 1)

    def test_a_staged_file_with_an_injected_key_is_refused_everywhere(self):
        self.stage()
        self.edit_staged(kind_override="update")
        code, out, errout = self.review("list")
        self.assertEqual(code, 2)
        self.assertEqual(out.strip(), "no proposals")
        self.assertIn("invalid staged file " + ID, errout)
        for command in ("show", "accept", "reject"):
            code, _, errout = self.review(command, ID)
            self.assertEqual(code, 2, command)
            self.assertIn("invalid", errout)
        self.assertEqual(self.kb_files(), [])
        self.assertFalse(os.path.exists(os.path.join(self.state, "decisions.json")))
        self.assertFalse(os.path.exists(os.path.join(self.state, "rejected.json")))

    def test_other_tampering_is_refused(self):
        self.stage()
        with open(self.staged_path(), encoding="utf-8") as fh:
            good = json.load(fh)
        bad = {
            "leak flag without reasons": {"leak_flag": True},
            "reasons without flag": {"leak_reasons": ["pattern"]},
            "unknown kind": {"kind": "replace"},
            "new with an existing slug": {"existing_slug": "other-rule-slug"},
            "session mismatch": {"session_id": "cccc3333-0000"},
            "model flag": {"model": "--tools"},
            "bad timestamp": {"created_at": "yesterday"},
            "evidence extra key": {"evidence": [dict(good["evidence"][0], extra=1)]},
            "title control character": {"title": "bad" + chr(7) + "title"},
            "bad type": {"type": "skill"},
        }
        for label, changes in bad.items():
            self.edit_staged(**dict(good, **changes))
            self.assertEqual(self.review("accept", ID)[0], 2, label)
        self.assertEqual(self.review("show", ID)[0], 2)

    def test_a_symlinked_staged_file_is_not_followed(self):
        self.stage()
        outside = os.path.join(self.tmp, "outside.json")
        shutil.copy(self.staged_path(), outside)
        os.remove(self.staged_path())
        os.symlink(outside, self.staged_path())
        code, _, errout = self.review("accept", ID)
        self.assertEqual(code, 2)
        self.assertIn("not a regular file", errout)


class AcceptNewTest(DecideCase):
    def accept(self, *extra):
        return self.review("accept", ID, *extra)

    def test_writes_a_valid_private_entry_and_records_the_decision(self):
        sibling = self.add_entry("private", "older-sibling-rule")
        os.chmod(sibling, 0o640)
        self.stage()
        code, out, errout = self.accept()
        self.assertEqual(code, 0, errout)
        path = self.entry_path("private")
        self.assertIn("written: " + path, out)
        self.assertIn("not committed", out)
        self.assertIn("by hand", out)
        entry = decide.kbentry_module().parse_entry(path)
        self.assertEqual((entry.name, entry.type, entry.status), (SLUG, "feedback", "active"))
        self.assertEqual(entry.description, "When committing code in a repo that has a formatter")
        self.assertIn("**Why:** The person fixed formatting by hand several times.", entry.body)
        self.assertIn("**How to apply:** Run the formatter and stage its changes before each commit.", entry.body)
        self.assertIn("Source: kb-learn proposal, session " + SESSION[:8], entry.body)
        self.assertNotIn("session_", self.read(path).decode())
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o640)
        self.assertFalse(os.path.exists(self.staged_path()))
        self.assertFalse(os.path.exists(os.path.dirname(self.staged_path())))
        record = self.decisions()[0]
        self.assertEqual({k: record[k] for k in ("id", "decision", "store", "slug", "kind")},
                         {"id": ID, "decision": "accepted", "store": "private", "slug": SLUG, "kind": "new"})
        self.assertRegex(record["time"], r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z$")
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.state, "decisions.json")).st_mode), 0o600)
        self.assertEqual(self.review("list")[1].strip(), "no proposals")
        self.assertEqual([p for p in os.listdir(self.state) if p.endswith(".tmp")], [])

    def test_search_kb_sees_the_new_entry(self):
        if not shutil.which("sqlite3"):
            self.fail("sqlite3 is required")
        shutil.copy(KB_SCRIPT, os.path.join(self.kb, "search-kb.sh"))
        self.stage()
        self.assertEqual(self.accept()[0], 0)
        env = dict(os.environ, KB_USAGE_LOG=os.path.join(self.tmp, "usage.log"), KB_EVENTS="off")
        for name in ("KB_PRIVATE_DIR", "KB_EVENT_ACTOR", "KB_SESSION_ID", "KB_LEARN_CHILD", "CLAUDECODE"):
            env.pop(name, None)
        found = subprocess.run(["bash", os.path.join(self.kb, "search-kb.sh"), SLUG, "--brief"], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        self.assertEqual(found.returncode, 0, found.stdout)
        self.assertIn(SLUG, found.stdout.decode())

    def test_the_kb_audit_accepts_the_new_entry(self):
        shutil.copy(KB_AUDIT, os.path.join(self.kb, "audit-kb.sh"))
        self.stage()
        self.assertEqual(self.accept()[0], 0)
        env = dict(os.environ, KB_HOOK_PYTHON="false")
        env.pop("KB_PRIVATE_DIR", None)
        audit = subprocess.run(["bash", os.path.join(self.kb, "audit-kb.sh")], env=env, cwd=self.tmp,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        text = audit.stdout.decode()
        self.assertEqual(audit.returncode, 0, text)
        self.assertNotIn("MISSING METADATA", text)
        self.assertNotIn("DUPLICATE SLUG", text)
        self.assertNotIn(SLUG, text)

    def test_user_and_reference_types_are_written_to_rules(self):
        self.stage(proposal(type="reference"))
        self.assertEqual(self.accept()[0], 0)
        self.assertEqual(decide.kbentry_module().parse_entry(self.entry_path("private")).type, "reference")

    def test_a_missing_rules_folder_is_created_and_a_missing_store_is_refused(self):
        shutil.rmtree(os.path.join(self.kb, "private", "rules"))
        self.stage()
        self.assertEqual(self.accept()[0], 0)
        self.assertTrue(os.path.isfile(self.entry_path("private")))
        shutil.rmtree(os.path.join(self.kb, "private"))
        self.stage()
        self.edit_staged(created_at="2030-01-01T00:00:00Z")
        code, _, errout = self.accept()
        self.assertEqual(code, 2)
        self.assertIn("store folder is missing", errout)

    def test_a_slug_that_exists_in_either_store_or_the_archive_is_refused(self):
        self.stage()
        before = self.kb_files()
        cases = {
            "private": self.add_entry("private", SLUG),
            "public": self.add_entry("public", SLUG),
            "archive": self.add_entry("private", SLUG, folder=os.path.join("archive", "rules")),
            "project folder": self.add_entry("public", SLUG, folder=os.path.join("projects", "general")),
            "symlink": None,
        }
        for label, path in cases.items():
            if path is None:
                os.symlink(os.path.join(self.tmp, "nowhere.md"), self.entry_path("private"))
            code, _, errout = self.accept()
            self.assertEqual(code, 2, label)
            self.assertIn("already exists", errout)
            self.assertTrue(os.path.isfile(self.staged_path()), label)
            if path:
                os.remove(path)
            else:
                os.remove(self.entry_path("private"))
        self.assertEqual(self.kb_files(), before)
        self.assertFalse(os.path.exists(os.path.join(self.state, "decisions.json")))

    def test_a_hand_edited_slug_with_path_characters_is_refused_at_accept(self):
        self.stage()
        for slug in ("../../escape", "a/b/c", "..", "UPPER-case", "x" * 90, ".hidden-slug"):
            self.edit_staged(slug=slug)
            code, _, errout = self.accept()
            self.assertEqual(code, 2, slug)
            self.assertIn("invalid", errout)
        for base, _, names in os.walk(self.tmp):
            self.assertNotIn("escape.md", names)
        self.assertEqual(self.kb_files(), [])

    def test_a_symlinked_rules_folder_is_refused(self):
        outside = os.path.join(self.tmp, "elsewhere")
        os.makedirs(outside)
        shutil.rmtree(os.path.join(self.kb, "private", "rules"))
        os.symlink(outside, os.path.join(self.kb, "private", "rules"))
        self.stage()
        code, _, errout = self.accept()
        self.assertEqual(code, 2)
        self.assertIn("symlink", errout)
        self.assertEqual(os.listdir(outside), [])
        self.assertTrue(os.path.isfile(self.staged_path()))

    def test_a_dangling_symlinked_rules_folder_is_refused(self):
        shutil.rmtree(os.path.join(self.kb, "private", "rules"))
        os.symlink(os.path.join(self.tmp, "not-there"), os.path.join(self.kb, "private", "rules"))
        self.stage()
        self.assertEqual(self.accept()[0], 2)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "not-there")))

    def test_a_second_accept_of_the_same_id_fails(self):
        self.stage()
        self.assertEqual(self.accept()[0], 0)
        before = self.read(self.entry_path("private"))
        code, _, errout = self.accept()
        self.assertEqual(code, 1)
        self.assertIn("no pending proposal", errout)
        self.assertEqual(self.read(self.entry_path("private")), before)
        self.assertEqual(len(self.decisions()), 1)

    def test_a_review_holding_the_lock_blocks_accept_and_reject(self):
        self.stage()
        with review.review_lock(self.state):
            for command in ("accept", "reject"):
                code, _, errout = self.review(command, ID)
                self.assertEqual(code, 2, command)
                self.assertIn("another review is running", errout)
        self.assertTrue(os.path.isfile(self.staged_path()))
        self.assertFalse(os.path.exists(self.entry_path("private")))
        self.assertEqual(self.accept()[0], 0)

    def test_the_lock_is_held_while_accept_writes(self):
        self.stage()
        seen = []

        def spy(final, text, mode):
            try:
                with review.review_lock(self.state):
                    seen.append("free")
            except review.ReviewError:
                seen.append("held")
            return real(final, text, mode)

        real = decide.write_new
        with mock.patch.object(decide, "write_new", spy):
            self.assertEqual(self.accept()[0], 0)
        self.assertEqual(seen, ["held"])

    def test_a_corrupt_decisions_file_stops_accept_before_any_write(self):
        self.stage()
        with open(os.path.join(self.state, "decisions.json"), "w") as fh:
            fh.write("{not json")
        code, _, errout = self.accept()
        self.assertEqual(code, 2)
        self.assertIn("decisions.json", errout)
        self.assertFalse(os.path.exists(self.entry_path("private")))
        self.assertEqual(self.cli("status")[0], 2)

    def test_a_failed_decision_record_names_the_written_file(self):
        self.stage()
        with mock.patch.object(review, "save_decisions", side_effect=OSError("disk")):
            code, _, errout = self.accept()
        self.assertEqual(code, 2)
        self.assertIn("do not accept " + ID + " again", errout)
        self.assertTrue(os.path.isfile(self.entry_path("private")))

    def test_the_command_never_runs_git(self):
        self.stage()
        with mock.patch("subprocess.Popen", side_effect=AssertionError("no process")):
            self.assertEqual(self.accept()[0], 0)
        with open(decide.__file__, encoding="utf-8") as fh:
            self.assertNotIn("subprocess", fh.read())


class AcceptPublicTest(DecideCase):
    def setUp(self):
        super().setUp()
        self.stage(proposal(suggested_store="public"))

    def accept_args(self):
        return ["review", "accept", ID, "--store", "public"]

    def test_without_a_terminal_it_exits_2_and_writes_nothing(self):
        before = self.kb_files()
        code, _, errout = self.review("accept", ID, "--store", "public")
        self.assertEqual(code, 2)
        self.assertIn("human", errout)
        self.assertIn("a run without a terminal cannot publish", errout)
        self.assertEqual(self.kb_files(), before)
        self.assertTrue(os.path.isfile(self.staged_path()))

    def test_the_prompt_shows_the_full_entry_text_before_the_answer_is_asked(self):
        self.edit_staged(why="First line of the reason.\nSecond line of the reason.")
        code, out = self.run_pty(self.accept_args(), "y")
        self.assertEqual(code, 0, out)
        before_prompt = out[:out.index("Publish to the PUBLIC store? [y/N]")]
        self.assertIn("Target: ", before_prompt)
        self.assertIn(SLUG + ".md", before_prompt)
        self.assertIn("name: " + SLUG, before_prompt)
        self.assertIn("**Why:** First line of the reason.\nSecond line of the reason.".replace("\n", "\r\n"), before_prompt)
        self.assertIn("**How to apply:** Run the formatter and stage its changes before each commit.", before_prompt)

    def test_a_piped_right_answer_is_not_a_terminal(self):
        before = self.kb_files()
        for answer in ("y\n", "Y\n", "yes\n", SLUG + "\n"):
            code, out = self.run_piped(self.accept_args(), answer)
            self.assertEqual(code, 2, (answer, out))
            self.assertIn("human", out)
            self.assertIn("a run without a terminal cannot publish", out)
        self.assertEqual(self.kb_files(), before)
        self.assertTrue(os.path.isfile(self.staged_path()))

    def test_there_is_no_flag_or_env_bypass(self):
        before = self.kb_files()
        for flag in ("--yes", "-y", "--force", "--confirm", "--no-confirm"):
            code, out = self.run_piped(self.accept_args() + [flag], "y\n")
            self.assertNotEqual(code, 0, (flag, out))
            self.assertIn("unrecognized arguments", out)
        env = dict(self.child_env(), KB_LEARN_YES="1", KB_LEARN_CONFIRM="y", YES="1", CI="1", KB_LEARN_ASSUME_YES="1")
        proc = subprocess.run([sys.executable, "-I", CLI_PATH] + self.accept_args(), input=b"y\n",
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, timeout=60)
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertIn("human", proc.stdout.decode("utf-8", "replace"))
        self.assertEqual(self.kb_files(), before)
        with open(decide.__file__, encoding="utf-8") as fh:
            source = fh.read()
        self.assertNotIn("environ", source)
        self.assertNotIn("getenv", source)
        self.assertNotIn("--yes", source)

    def test_y_or_capital_y_on_a_terminal_publishes(self):
        code, out = self.run_pty(self.accept_args(), " Y ")
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.isfile(self.entry_path("public")))

    def test_the_slug_is_not_an_answer(self):
        before = self.kb_files()
        code, out = self.run_pty(self.accept_args(), SLUG)
        self.assertEqual(code, 1, out)
        self.assertIn("not confirmed", out)
        self.assertEqual(self.kb_files(), before)
        self.assertTrue(os.path.isfile(self.staged_path()))

    def test_eof_at_the_prompt_aborts_with_exit_1(self):
        before = self.kb_files()
        code, out = self.run_pty(self.accept_args(), EOF)
        self.assertEqual(code, 1, out)
        self.assertIn("not confirmed", out)
        self.assertEqual(self.kb_files(), before)
        self.assertTrue(os.path.isfile(self.staged_path()))

    def test_a_typed_y_on_a_terminal_publishes(self):
        code, out = self.run_pty(self.accept_args(), "y")
        self.assertEqual(code, 0, out)
        path = self.entry_path("public")
        entry = decide.kbentry_module().parse_entry(path)
        self.assertEqual(entry.name, SLUG)
        self.assertNotIn("Source:", entry.body)
        self.assertNotIn("kb-learn proposal", entry.body)
        self.assertEqual(self.decisions()[0]["store"], "public")
        self.assertFalse(os.path.isfile(self.staged_path()))
        self.assertIn("leak hook", out)

    def test_a_wrong_confirmation_writes_nothing(self):
        before = self.kb_files()
        for answer in ("n", "N", "no", "yes please", "yes", "yy", "", SLUG, SLUG + "x", "RUN-FORMATTER-BEFORE-COMMIT"):
            code, out = self.run_pty(self.accept_args(), answer)
            self.assertEqual(code, 1, (answer, out))
            self.assertIn("not confirmed", out)
        self.assertEqual(self.kb_files(), before)
        self.assertTrue(os.path.isfile(self.staged_path()))
        self.assertFalse(os.path.exists(os.path.join(self.state, "decisions.json")))

    def test_without_a_terminal_a_flagged_proposal_still_gets_the_human_message(self):
        self.edit_staged(leak_flag=True, leak_reasons=["pattern"], why="Pasted " + SESSION_URL + " once.")
        code, _, errout = self.review("accept", ID, "--store", "public")
        self.assertEqual(code, 2)
        self.assertIn("human", errout)
        self.assertNotIn("leak", errout)

    def test_a_leak_flagged_proposal_cannot_go_public(self):
        self.edit_staged(leak_flag=True, leak_reasons=["pattern"])
        before = self.kb_files()
        code, out = self.run_pty(self.accept_args(), "y")
        self.assertEqual(code, 2, out)
        self.assertIn("leak-flagged", out)
        self.assertEqual(self.kb_files(), before)

    def test_a_fresh_scan_hit_blocks_public_even_when_the_flag_is_false(self):
        self.edit_staged(why="The person pasted " + SESSION_URL + " into the chat.")
        before = self.kb_files()
        code, out = self.run_pty(self.accept_args(), "y")
        self.assertEqual(code, 2, out)
        self.assertIn("fresh leak scan", out)
        self.assertIn("pattern", out)
        self.assertEqual(self.kb_files(), before)
        self.assertNotIn("0123456789abcdef", out)

    def test_a_non_ascii_text_blocks_public(self):
        self.edit_staged(how_to_apply="Run the formatter аnd stage its changes.")
        code, out = self.run_pty(self.accept_args(), "y")
        self.assertEqual(code, 2, out)
        self.assertIn("non-ascii", out)

    def test_a_missing_private_patterns_file_blocks_public(self):
        os.remove(self.private_patterns_path())
        code, out = self.run_pty(self.accept_args(), "y")
        self.assertEqual(code, 2, out)
        self.assertIn("no-private-patterns", out)
        self.assertFalse(os.path.exists(self.entry_path("public")))

    def test_the_same_text_is_fine_in_the_private_store(self):
        self.edit_staged(why="The person pasted " + SESSION_URL + " into the chat.")
        self.assertEqual(self.review("accept", ID)[0], 0)

    def test_a_leak_flagged_proposal_may_go_private(self):
        self.edit_staged(leak_flag=True, leak_reasons=["pattern"])
        self.assertEqual(self.review("accept", ID, "--store", "private")[0], 0)


class AcceptUpdateTest(DecideCase):
    EXISTING = (b"---\nname: " + SLUG.encode() + b'\ndescription: "An existing formatter rule"\ntype: feedback\n'
                b"tags: [x]\nstatus: active\n---\n\nOld body text.\n\n## Related\n\n- [[other-rule]]\n")

    def make_existing(self, store, data=None, mode=0o640):
        path = self.add_entry(store, SLUG)
        with open(path, "wb") as fh:
            fh.write(self.EXISTING if data is None else data)
        os.chmod(path, mode)
        return path

    def accept(self, *extra):
        with mock.patch.object(decide, "today", lambda: DAY):
            return self.review("accept", ID, *extra)

    def expected_addition(self):
        return ("\n## Addition (kb-learn, %s)\n\n**Why:** The person fixed formatting by hand several times."
                "\n\n**How to apply:** Run the formatter and stage its changes before each commit.\n" % DAY).encode()

    def test_update_appends_and_leaves_the_rest_byte_identical(self):
        path = self.make_existing("private")
        self.stage()
        self.assertIn("kind: update", self.review("show", ID)[1])
        code, out, errout = self.accept()
        self.assertEqual(code, 0, errout)
        self.assertEqual(self.read(path), self.EXISTING + self.expected_addition())
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o640)
        self.assertIn("written: " + path, out)
        record = self.decisions()[0]
        self.assertEqual((record["kind"], record["store"], record["slug"]), ("update", "private", SLUG))
        self.assertEqual(self.kb_files(), [path])

    def test_a_file_without_a_final_newline_still_only_gains_bytes(self):
        data = self.EXISTING.rstrip(b"\n")
        path = self.make_existing("private", data)
        self.stage()
        self.assertEqual(self.accept()[0], 0)
        after = self.read(path)
        self.assertTrue(after.startswith(data))
        self.assertTrue(after.endswith(self.expected_addition()))

    def test_a_private_entry_takes_leak_flagged_text(self):
        path = self.make_existing("private")
        self.stage()
        self.edit_staged(leak_flag=True, leak_reasons=["pattern"], why="Pasted " + SESSION_URL + " once.")
        self.assertEqual(self.accept()[0], 0)
        self.assertIn(SESSION_URL.encode(), self.read(path))

    def test_the_entry_comes_from_the_scan_not_from_the_staged_store_field(self):
        path = self.make_existing("private")
        self.stage()
        self.edit_staged(existing_store="public")
        self.assertEqual(self.accept()[0], 0)
        self.assertTrue(self.read(path).endswith(self.expected_addition()))
        self.assertEqual(self.decisions()[0]["store"], "private")

    def test_a_missing_entry_is_refused(self):
        path = self.make_existing("private")
        self.stage()
        os.remove(path)
        code, _, errout = self.accept()
        self.assertEqual(code, 2)
        self.assertIn("existing entry is missing", errout)
        self.assertTrue(os.path.isfile(self.staged_path()))
        self.assertFalse(os.path.exists(path))

    def test_an_archived_entry_is_not_an_update_target(self):
        self.make_existing("private")
        self.stage()
        live = self.entry_path("private")
        archived_dir = os.path.join(self.kb, "private", "archive", "rules")
        os.makedirs(archived_dir)
        shutil.move(live, os.path.join(archived_dir, SLUG + ".md"))
        self.assertEqual(self.accept()[0], 2)

    def test_a_staged_existing_slug_with_path_characters_is_refused(self):
        self.make_existing("private")
        self.stage()
        self.edit_staged(existing_slug="../../etc/passwd")
        self.assertEqual(self.accept()[0], 2)

    def test_a_symlinked_entry_is_not_followed(self):
        path = self.make_existing("private")
        outside = os.path.join(self.tmp, "outside-entry.md")
        shutil.move(path, outside)
        os.symlink(outside, path)
        self.stage()
        code, _, errout = self.accept()
        self.assertEqual(code, 2)
        self.assertIn("symlink", errout)
        self.assertEqual(self.read(outside), self.EXISTING)

    def test_a_store_flag_that_disagrees_with_the_entry_is_refused(self):
        path = self.make_existing("private")
        self.stage()
        code, _, errout = self.accept("--store", "public")
        self.assertEqual(code, 2)
        self.assertIn("private store", errout)
        self.assertEqual(self.read(path), self.EXISTING)

    def test_a_public_entry_with_private_proposal_text_is_refused(self):
        path = self.make_existing("public")
        self.stage(proposal(suggested_store="private"))
        code, _, errout = self.accept()
        self.assertEqual(code, 2)
        self.assertIn("proposal text is private", errout)
        self.assertEqual(self.read(path), self.EXISTING)
        self.assertTrue(os.path.isfile(self.staged_path()))

    def test_a_public_entry_with_a_leak_flagged_proposal_is_refused(self):
        path = self.make_existing("public")
        self.stage(proposal(suggested_store="public"))
        self.edit_staged(leak_flag=True, leak_reasons=["pattern"])
        code, out = self.run_pty(["review", "accept", ID], "y")
        self.assertEqual(code, 2, out)
        self.assertIn("leak-flagged", out)
        self.assertEqual(self.read(path), self.EXISTING)

    def test_a_public_entry_needs_a_terminal_and_a_y(self):
        path = self.make_existing("public")
        self.stage(proposal(suggested_store="public"))
        self.assertEqual(self.accept()[0], 2)
        self.assertEqual(self.run_piped(["review", "accept", ID], "y\n")[0], 2)
        self.assertEqual(self.run_pty(["review", "accept", ID], "nope")[0], 1)
        self.assertEqual(self.run_pty(["review", "accept", ID], SLUG)[0], 1)
        self.assertEqual(self.run_pty(["review", "accept", ID], EOF)[0], 1)
        self.assertEqual(self.read(path), self.EXISTING)

    def test_a_public_entry_is_appended_after_a_fresh_scan_and_confirmation(self):
        path = self.make_existing("public")
        self.stage(proposal(suggested_store="public"))
        code, out = self.run_pty(["review", "accept", ID], "y")
        self.assertEqual(code, 0, out)
        after = self.read(path)
        self.assertTrue(after.startswith(self.EXISTING + b"\n## Addition (kb-learn, "))
        self.assertNotIn(b"Source:", after)

    def test_the_prompt_shows_the_full_addition_before_the_answer_is_asked(self):
        self.make_existing("public")
        self.stage(proposal(suggested_store="public"))
        code, out = self.run_pty(["review", "accept", ID], "y")
        self.assertEqual(code, 0, out)
        before_prompt = out[:out.index("Publish to the PUBLIC store? [y/N]")]
        self.assertIn("Target: ", before_prompt)
        self.assertIn("## Addition (kb-learn, ", before_prompt)
        self.assertIn("**Why:** The person fixed formatting by hand several times.", before_prompt)
        self.assertIn("**How to apply:** Run the formatter and stage its changes before each commit.", before_prompt)

    def test_a_fresh_scan_hit_blocks_an_append_to_a_public_entry(self):
        path = self.make_existing("public")
        self.stage(proposal(suggested_store="public"))
        self.edit_staged(why="Pasted " + SESSION_URL + " once.")
        code, out = self.run_pty(["review", "accept", ID], "y")
        self.assertEqual(code, 2, out)
        self.assertEqual(self.read(path), self.EXISTING)

    def test_the_append_only_guard_stops_a_changed_prefix(self):
        path = self.make_existing("private")
        self.stage()

        def damaging(original, addition):
            return b"X" + original[1:] + addition

        with mock.patch.object(decide, "append_text", damaging):
            code, _, errout = self.accept()
        self.assertEqual(code, 2)
        self.assertIn("change existing text", errout)
        self.assertEqual(self.read(path), self.EXISTING)
        self.assertTrue(os.path.isfile(self.staged_path()))
        self.assertEqual([n for n in os.listdir(os.path.dirname(path)) if n.startswith(".")], [])

    def test_the_append_only_guard_stops_extra_bytes_in_the_addition(self):
        path = self.make_existing("private")
        self.stage()
        with mock.patch.object(decide, "append_text", lambda original, addition: original + b"junk\n" + addition):
            self.assertEqual(self.accept()[0], 2)
        self.assertEqual(self.read(path), self.EXISTING)

    def test_an_edit_made_while_the_update_is_prepared_is_not_overwritten(self):
        path = self.make_existing("private")
        self.stage()
        real = decide.append_text

        def racing(original, addition):
            with open(path, "ab") as fh:
                fh.write(b"edited meanwhile\n")
            return real(original, addition)

        with mock.patch.object(decide, "append_text", racing):
            code, _, errout = self.accept()
        self.assertEqual(code, 2)
        self.assertIn("changed while", errout)
        self.assertEqual(self.read(path), self.EXISTING + b"edited meanwhile\n")


class RejectTest(DecideCase):
    def test_reject_records_and_removes_the_proposal(self):
        self.stage()
        code, out, errout = self.review("reject", ID, "--reason", "too " + chr(27) + "[31mvague" + chr(7) + "\n" + "x" * 300)
        self.assertEqual(code, 0, errout)
        self.assertIn("rejected: " + ID, out)
        record = self.rejected()[0]
        self.assertEqual(record["slug"], SLUG)
        self.assertEqual(record["description_sha256"],
                         review.description_hash("When committing code in a repo that has a formatter"))
        self.assertTrue(record["reason"].startswith("too vague x"))
        self.assertEqual(len(record["reason"]), 200)
        self.assertNotIn(chr(27), record["reason"])
        self.assertNotIn(chr(7), record["reason"])
        self.assertRegex(record["time"], r"^[0-9]{4}-")
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.state, "rejected.json")).st_mode), 0o600)
        self.assertFalse(os.path.exists(self.staged_path()))
        self.assertEqual(self.kb_files(), [])
        self.assertEqual(self.review("reject", ID)[0], 1)

    def test_reject_without_a_reason(self):
        self.stage()
        self.assertEqual(self.review("reject", ID)[0], 0)
        self.assertEqual(self.rejected()[0]["reason"], "")

    def test_propose_drops_a_rejected_slug_or_description_afterwards(self):
        self.stage(proposal(), proposal(slug="stop-restating-code", description="Do not restate the code in comments",
                                         evidence=[{"turn": 3, "quote": "stop adding comments that restate the code"}]),
                   proposal(slug="never-edit-lockfile", description="Never edit the generated lockfile by hand",
                            evidence=[{"turn": 5, "quote": "never edit the generated lockfile by hand"}]))
        self.assertEqual(self.review("reject", ID)[0], 0)
        self.assertEqual(self.review("reject", SESSION[:8] + "-2")[0], 0)
        again = [
            proposal(),
            proposal(slug="stop-restating-code-in-comments", description="  do NOT restate the code   in comments ",
                     evidence=[{"turn": 3, "quote": "stop adding comments that restate the code"}]),
            proposal(slug="never-edit-lockfile", description="A different description for the lockfile rule",
                     evidence=[{"turn": 5, "quote": "never edit the generated lockfile by hand"}]),
            proposal(slug="fresh-unrelated-rule", description="Something nobody rejected before",
                     evidence=[{"turn": 5, "quote": "never edit the generated lockfile by hand"}]),
        ]
        again[2]["slug"] = "stop-restating-code"
        runner, code, out, errout = self.propose(again, "--force", "--json")
        self.assertEqual(code, 0, errout)
        result = json.loads(out)
        self.assertEqual(result["rejected_before"], 3)
        self.assertEqual(result["dropped"], 3)
        self.assertEqual(result["proposals"], 1)
        self.assertEqual(sorted(self.staged()), [SESSION + "/1.json"])
        self.assertEqual(self.staged()[SESSION + "/1.json"]["slug"], "fresh-unrelated-rule")
        self.assertEqual(self.reviewed()[SESSION]["dropped"], 3)

    def test_the_text_output_names_the_count(self):
        self.stage()
        self.review("reject", ID)
        runner, code, out, errout = self.propose([proposal()], "--force")
        self.assertIn("rejected_before: 1", out)

    def test_a_corrupt_rejected_file_stops_propose_before_the_model_call(self):
        with open(os.path.join(self.state, "rejected.json"), "w") as fh:
            fh.write("[]")
        runner, code, out, errout = self.propose([proposal()])
        self.assertEqual(code, 2)
        self.assertIn("rejected.json", errout)
        self.assertEqual(runner.calls, [])

    def test_an_accepted_proposal_is_not_filtered_by_a_reject_of_another_slug(self):
        self.stage(proposal(), proposal(slug="stop-restating-code", description="Do not restate the code in comments",
                                         evidence=[{"turn": 3, "quote": "stop adding comments that restate the code"}]))
        self.review("reject", SESSION[:8] + "-2")
        self.assertEqual(self.review("accept", ID)[0], 0)


class StatusTest(DecideCase):
    def test_status_counts_pending_accepted_and_rejected(self):
        self.stage(proposal(), proposal(slug="stop-restating-code", description="Do not restate the code in comments",
                                         evidence=[{"turn": 3, "quote": "stop adding comments that restate the code"}]),
                   proposal(slug="never-edit-lockfile", description="Never edit the generated lockfile by hand",
                            evidence=[{"turn": 5, "quote": "never edit the generated lockfile by hand"}]))
        out = self.cli("status")[1]
        self.assertIn("proposals_pending: 3", out)
        self.assertIn("proposals_accepted: 0", out)
        self.assertIn("proposals_rejected: 0", out)
        self.assertEqual(self.review("accept", ID)[0], 0)
        self.assertEqual(self.review("reject", SESSION[:8] + "-2")[0], 0)
        out = self.cli("status")[1]
        self.assertIn("proposals_pending: 1", out)
        self.assertIn("proposals_accepted: 1", out)
        self.assertIn("proposals_rejected: 1", out)

    def test_a_hand_edited_records_file_exits_2(self):
        for name, body in (("decisions.json", '{"decisions": [{"id": "x"}]}'), ("rejected.json", '{"rejected": 3}')):
            with open(os.path.join(self.state, name), "w") as fh:
                fh.write(body)
            self.assertEqual(self.cli("status")[0], 2, name)
            os.remove(os.path.join(self.state, name))


class ControlCharacterTest(DecideCase):
    def tab_text(self, text="Run the formatter before each commit"):
        return text + chr(9) + "../private/rules/" + SLUG + ".md" + chr(9) + "public"

    def test_propose_refuses_a_tab_in_a_one_line_field(self):
        for key in ("title", "description"):
            runner, code, out, errout = self.propose([proposal(**{key: self.tab_text()})], "--force")
            self.assertEqual(code, 2, key)
            self.assertEqual(self.staged(), {}, key)

    def test_accept_revalidates_a_staged_tab_in_title_description_and_slug(self):
        self.stage()
        before = self.kb_files()
        for key, value in (("title", self.tab_text()), ("description", self.tab_text()), ("slug", "run" + chr(9) + "formatter"),
                           ("description", "bell" + chr(7)), ("title", "del" + chr(127))):
            self.edit_staged(**{key: value})
            code, _, errout = self.review("accept", ID)
            self.assertEqual(code, 2, (key, value))
            self.assertIn("invalid", errout)
            self.assertEqual(self.review("show", ID)[0], 2)
        self.assertEqual(self.kb_files(), before)
        self.assertFalse(os.path.exists(os.path.join(self.state, "decisions.json")))

    def test_a_tab_in_the_body_fields_is_written_as_a_space(self):
        self.stage()
        self.edit_staged(why="first" + chr(9) + "second", how_to_apply="one" + chr(9) + "two")
        self.assertEqual(self.review("accept", ID)[0], 0)
        text = self.read(self.entry_path("private")).decode()
        self.assertNotIn(chr(9), text)
        self.assertIn("**Why:** first second", text)
        self.assertIn("**How to apply:** one two", text)


class BodyStructureTest(DecideCase):
    def test_accept_refuses_a_heading_or_source_line_in_a_staged_body(self):
        self.stage()
        before = self.kb_files()
        for key in ("why", "how_to_apply"):
            for text in ("fine\n# Heading", "fine\n  ## Addition (kb-learn, 2026-01-01)", "fine\nSource: kb-learn proposal, session 1234",
                         "fine\n  source: forged"):
                self.edit_staged(**{key: text})
                code, _, errout = self.review("accept", ID)
                self.assertEqual(code, 2, (key, text))
                self.assertIn("heading or Source line", errout)
        self.assertEqual(self.kb_files(), before)

    def test_propose_refuses_a_heading_line(self):
        runner, code, out, errout = self.propose([proposal(why="fine\n# Heading")], "--force")
        self.assertEqual(code, 2)
        self.assertEqual(self.staged(), {})


class StoreRootTest(DecideCase):
    def test_a_private_folder_that_links_to_the_public_store_is_refused(self):
        shutil.rmtree(os.path.join(self.kb, "private"))
        os.makedirs(os.path.join(self.kb, "entries", "rules"), exist_ok=True)
        os.symlink(os.path.join(self.kb, "entries"), os.path.join(self.kb, "private"))
        self.stage()
        code, _, errout = self.review("accept", ID)
        self.assertEqual(code, 2)
        self.assertIn("overlap", errout)
        self.assertEqual(os.listdir(os.path.join(self.kb, "entries", "rules")), [])
        self.assertTrue(os.path.isfile(self.staged_path()))
        self.assertFalse(os.path.exists(os.path.join(self.state, "decisions.json")))

    def test_a_store_inside_the_other_is_refused_for_update_too(self):
        shutil.rmtree(os.path.join(self.kb, "private"))
        inner = os.path.join(self.kb, "entries", "inner")
        os.makedirs(os.path.join(inner, "rules"))
        os.symlink(inner, os.path.join(self.kb, "private"))
        self.stage()
        self.assertEqual(self.review("accept", ID)[0], 2)
        self.assertEqual(os.listdir(os.path.join(inner, "rules")), [])
        self.add_entry("private", SLUG)
        self.stage()
        self.edit_staged(created_at="2030-01-01T00:00:00Z")
        self.assertEqual(self.review("accept", ID)[0], 2)

    def test_a_private_store_that_links_to_a_separate_folder_is_allowed(self):
        elsewhere = os.path.join(self.tmp, "elsewhere-private")
        os.makedirs(os.path.join(elsewhere, "rules"))
        shutil.rmtree(os.path.join(self.kb, "private"))
        os.symlink(elsewhere, os.path.join(self.kb, "private"))
        self.stage()
        code, _, errout = self.review("accept", ID)
        self.assertEqual(code, 0, errout)
        self.assertTrue(os.path.isfile(os.path.join(elsewhere, "rules", SLUG + ".md")))


class AcceptRetryTest(DecideCase):
    EXISTING = AcceptUpdateTest.EXISTING
    make_existing = AcceptUpdateTest.make_existing

    def accept_on(self, day):
        with mock.patch.object(decide, "today", lambda: day):
            return self.review("accept", ID)

    def additions(self, path):
        return self.read(path).count(b"## Addition (kb-learn,")

    def failing_remove(self):
        real = os.remove

        def remove(path, *args, **kwargs):
            if str(path).endswith(os.path.join(SESSION, "1.json")):
                raise OSError(13, "Permission denied")
            return real(path, *args, **kwargs)

        return mock.patch("os.remove", remove)

    def test_a_failure_right_after_the_write_does_not_append_twice(self):
        path = self.make_existing("private")
        self.stage()
        real = decide.write_update

        def write_then_fail(target, addition):
            real(target, addition)
            raise OSError(5, "cut short")

        with mock.patch.object(decide, "write_update", write_then_fail):
            self.assertEqual(self.accept_on(DAY)[0], 2)
        self.assertEqual(self.additions(path), 1)
        self.assertTrue(os.path.isfile(self.staged_path()))
        after_first = self.read(path)
        code, _, errout = self.accept_on("2026-03-05")
        self.assertEqual(code, 2)
        self.assertIn("already holds this addition", errout)
        self.assertEqual(self.read(path), after_first)
        self.assertTrue(os.path.isfile(self.staged_path()))
        self.assertFalse(os.path.exists(os.path.join(self.state, "decisions.json")))

    def test_a_failed_decision_record_does_not_let_a_retry_append_again(self):
        path = self.make_existing("private")
        self.stage()
        with mock.patch.object(review, "save_decisions", side_effect=OSError("disk")):
            code, _, errout = self.accept_on(DAY)
        self.assertEqual(code, 2)
        self.assertIn("decision was not recorded", errout)
        after_first = self.read(path)
        for day in (DAY, "2026-04-01"):
            code, _, errout = self.accept_on(day)
            self.assertEqual(code, 2)
            self.assertEqual(self.read(path), after_first)
        self.assertEqual(self.additions(path), 1)
        self.assertFalse(os.path.exists(os.path.join(self.state, "decisions.json")))

    def test_a_failed_staged_file_removal_says_the_decision_is_recorded(self):
        path = self.make_existing("private")
        self.stage()
        with self.failing_remove():
            code, _, errout = self.accept_on(DAY)
        self.assertEqual(code, 2)
        self.assertIn("decision IS recorded", errout)
        self.assertIn("staged file could not be removed", errout)
        self.assertNotIn("was not recorded", errout)
        self.assertEqual(len(self.decisions()), 1)
        self.assertEqual(self.decisions()[0]["created_at"], self.staged()[SESSION + "/1.json"]["created_at"])
        self.assertTrue(os.path.isfile(self.staged_path()))
        after_first = self.read(path)
        code, out, errout = self.accept_on("2026-03-05")
        self.assertEqual(code, 0, errout)
        self.assertIn("already accepted", out)
        self.assertEqual(self.read(path), after_first)
        self.assertEqual(self.additions(path), 1)
        self.assertEqual(len(self.decisions()), 1)
        self.assertFalse(os.path.exists(self.staged_path()))
        self.assertEqual(self.review("list")[1].strip(), "no proposals")

    def test_a_failed_staged_file_removal_of_a_new_entry_is_cleared_by_a_retry(self):
        self.stage()
        with self.failing_remove():
            self.assertEqual(self.review("accept", ID)[0], 2)
        written = self.read(self.entry_path("private"))
        code, out, errout = self.review("accept", ID)
        self.assertEqual(code, 0, errout)
        self.assertIn("already accepted", out)
        self.assertEqual(self.read(self.entry_path("private")), written)
        self.assertEqual(len(self.decisions()), 1)
        self.assertFalse(os.path.exists(self.staged_path()))

    def test_a_reused_id_with_another_created_at_is_a_new_proposal(self):
        self.stage()
        self.assertEqual(self.review("accept", ID)[0], 0)
        self.stage(proposal(slug="stop-restating-code", title="Stop restating the code",
                            description="Do not restate the code in comments",
                            evidence=[{"turn": 3, "quote": "stop adding comments that restate the code"}]))
        self.edit_staged(created_at="2030-01-01T00:00:00Z")
        code, out, errout = self.review("accept", ID)
        self.assertEqual(code, 0, errout)
        self.assertIn("written:", out)
        self.assertTrue(os.path.isfile(self.entry_path("private", "stop-restating-code")))
        self.assertEqual(len(self.decisions()), 2)

    def test_a_decisions_file_without_created_at_still_loads(self):
        with open(os.path.join(self.state, "decisions.json"), "w", encoding="utf-8") as fh:
            json.dump({"decisions": [{"id": "x-1", "decision": "accepted", "time": "2026-01-01T00:00:00Z",
                                      "store": "private", "slug": "old-rule-slug", "kind": "new"}]}, fh)
        self.assertEqual(self.cli("status")[0], 0)
        self.stage()
        self.assertEqual(self.review("accept", ID)[0], 0)
        self.assertEqual(len(self.decisions()), 2)


class RejectUndoTest(DecideCase):
    EXISTING = AcceptUpdateTest.EXISTING
    make_existing = AcceptUpdateTest.make_existing

    def test_rejecting_an_update_records_only_the_description_hash(self):
        self.make_existing("private")
        self.stage()
        self.assertEqual(self.staged()[SESSION + "/1.json"]["kind"], "update")
        self.assertEqual(self.review("reject", ID, "--reason", "too vague")[0], 0)
        record = self.rejected()[0]
        self.assertEqual(record["slug"], "")
        self.assertEqual(record["description_sha256"],
                         review.description_hash("When committing code in a repo that has a formatter"))

    def test_a_rejected_update_does_not_block_a_later_update_to_the_same_rule(self):
        self.make_existing("private")
        self.stage()
        self.assertEqual(self.review("reject", ID)[0], 0)
        runner, code, out, errout = self.propose(
            [proposal(description="A different trigger for the formatter rule", why="New information the person gave.")],
            "--force", "--json")
        self.assertEqual(code, 0, errout)
        result = json.loads(out)
        self.assertEqual((result["proposals"], result["rejected_before"]), (1, 0))
        runner, code, out, errout = self.propose([proposal()], "--force", "--json")
        self.assertEqual(json.loads(out)["rejected_before"], 1)

    def test_rejecting_a_new_proposal_keeps_the_slug(self):
        self.stage()
        self.assertEqual(self.review("reject", ID)[0], 0)
        self.assertEqual(self.rejected()[0]["slug"], SLUG)
        runner, code, out, errout = self.propose([proposal(description="Another description entirely here")], "--force", "--json")
        self.assertEqual(json.loads(out)["rejected_before"], 1)

    def test_rejected_lists_the_records_with_cleaned_text(self):
        self.assertEqual(self.review("rejected")[1].strip(), "no rejected proposals")
        self.stage()
        self.review("reject", ID, "--reason", "too vague")
        self.make_existing("private")
        self.stage(proposal(slug="stop-restating-code", title="Stop restating code", description="Do not restate the code in comments"))
        self.edit_staged(existing_slug=None)
        code, out, errout = self.review("rejected")
        self.assertEqual(code, 0, errout)
        line = out.strip()
        self.assertTrue(line.startswith(ID + "  " + SLUG + "  "), line)
        self.assertIn("too vague", line)
        self.assertRegex(line, r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
        data = self.rejected()
        data.append({"id": "cccc3333-1", "slug": "", "description_sha256": "0123456789abcdef" * 4,
                     "reason": "x" + chr(27) + "[31m red" + chr(7) + chr(9) + "tab", "time": "2026-02-02T00:00:00Z"})
        with open(os.path.join(self.state, "rejected.json"), "w", encoding="utf-8") as fh:
            json.dump({"rejected": data}, fh)
        out = self.review("rejected")[1]
        self.assertIn("cccc3333-1  description sha256:0123456789ab  2026-02-02  x red tab", out)
        for ch in (chr(27), chr(7), chr(9)):
            self.assertNotIn(ch, out)

    def test_forget_removes_one_record_and_propose_accepts_the_idea_again(self):
        self.stage()
        self.review("reject", ID)
        runner, code, out, errout = self.propose([proposal()], "--force", "--json")
        self.assertEqual(json.loads(out)["proposals"], 0)
        code, out, errout = self.review("forget", ID)
        self.assertEqual(code, 0, errout)
        self.assertIn("forgotten: " + ID, out)
        self.assertEqual(self.rejected(), [])
        self.assertEqual([n for n in os.listdir(self.state) if n.endswith(".tmp")], [])
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.state, "rejected.json")).st_mode), 0o600)
        runner, code, out, errout = self.propose([proposal()], "--force", "--json")
        result = json.loads(out)
        self.assertEqual((result["proposals"], result["rejected_before"]), (1, 0))
        self.assertEqual(self.review("rejected")[1].strip(), "no rejected proposals")

    def test_forget_with_an_unknown_id_or_no_state_exits_1(self):
        self.stage()
        self.review("reject", ID)
        self.assertEqual(self.review("forget", "zzzz0000-9")[0], 1)
        self.assertEqual(len(self.rejected()), 1)
        shutil.rmtree(self.state)
        self.assertEqual(self.review("forget", ID)[0], 1)
        self.assertEqual(self.review("rejected")[1].strip(), "no rejected proposals")

    def test_forget_with_a_shared_id_needs_the_time(self):
        self.stage()
        self.review("reject", ID)
        data = self.rejected()
        data.append(dict(data[0], slug="other-rule-slug", time="2026-02-02T00:00:00Z"))
        with open(os.path.join(self.state, "rejected.json"), "w", encoding="utf-8") as fh:
            json.dump({"rejected": data}, fh)
        code, _, errout = self.review("forget", ID)
        self.assertEqual(code, 1)
        self.assertIn("--time", errout)
        self.assertEqual(len(self.rejected()), 2)
        code, _, errout = self.review("forget", ID, "--time", "2026-02-02T00:00:00Z")
        self.assertEqual(code, 0, errout)
        self.assertEqual([r["slug"] for r in self.rejected()], [SLUG])

    def test_forget_waits_for_the_review_lock(self):
        self.stage()
        self.review("reject", ID)
        with review.review_lock(self.state):
            code, _, errout = self.review("forget", ID)
        self.assertEqual(code, 2)
        self.assertIn("another review is running", errout)
        self.assertEqual(len(self.rejected()), 1)


if __name__ == "__main__":
    unittest.main()
