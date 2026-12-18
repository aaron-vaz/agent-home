"""Unit tests for kb/learn. Run: python3 -I kb/learn/tests/test_learn.py"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import contextlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402

import cli  # noqa: E402
import index as idx  # noqa: E402
import normalize  # noqa: E402
from readers import claude  # noqa: E402

SESSION = "aaaa1111-0000-4000-8000-000000000001"


def record(kind, content, **extra):
    rec = {"type": kind, "sessionId": SESSION, "cwd": "/work/alpha",
           "timestamp": "2026-03-01T10:00:00Z", "message": {"role": kind, "content": content}}
    rec.update(extra)
    return rec


def write_jsonl(path, records, raw_lines=()):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")
        for line in raw_lines:
            fh.write(line + "\n")


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def read(self, records, raw_lines=()):
        path = os.path.join(self.tmp, "proj", "s.jsonl")
        write_jsonl(path, records, raw_lines)
        return claude.read(path)

    def texts(self, result):
        return [t["text"] for t in result.turns]


class NormalizeTest(unittest.TestCase):
    def test_ansi_and_control_chars_stripped(self):
        raw = "\x1b[31mred\x1b[0m \x1b]0;title\x07ok\x07\x00 tab\tline\r\nnext \x9b"
        self.assertEqual(normalize.clean_text(raw), "red ok tab\tline\nnext ")

    def test_cap_and_truncated_flag(self):
        turn = normalize.build_turn("s", "p", "t", 0, "user", "x" * 25000, [])
        self.assertEqual(len(turn["text"]), normalize.TEXT_CAP)
        self.assertTrue(turn["truncated"])
        short = normalize.build_turn("s", "p", "t", 0, "user", "x" * 20000, [])
        self.assertFalse(short["truncated"])

    def test_empty_turn_dropped_but_tool_only_kept(self):
        self.assertIsNone(normalize.build_turn("s", "p", "t", 0, "user", " \n", []))
        turn = normalize.build_turn("s", "p", "t", 0, "assistant", "", ["Grep"])
        self.assertEqual(turn["tools"], ["Grep"])


class ClaudeReaderTest(TempDirCase):
    def test_string_and_block_content(self):
        result = self.read([
            record("user", "plain quokka question"),
            record("assistant", [{"type": "text", "text": "block "}, {"type": "text", "text": "answer"}]),
        ])
        self.assertEqual(self.texts(result), ["plain quokka question", "block \n\nanswer"])
        self.assertEqual([t["idx"] for t in result.turns], [0, 1])
        self.assertEqual(result.session_id, SESSION)
        self.assertEqual(result.turns[0]["project"], "/work/alpha")

    def test_tool_use_name_kept_and_result_body_dropped(self):
        result = self.read([
            record("assistant", [{"type": "tool_use", "name": "Grep", "input": {"q": "inputword"}}]),
            record("user", [{"type": "tool_result", "content": "resultbody pelican"}]),
        ])
        self.assertEqual(len(result.turns), 1)
        self.assertEqual(result.turns[0]["tools"], ["Grep"])
        self.assertEqual(result.turns[0]["text"], "")
        self.assertNotIn("pelican", json.dumps(result.turns))
        self.assertNotIn("inputword", json.dumps(result.turns))

    def test_thinking_dropped(self):
        result = self.read([record("assistant", [
            {"type": "thinking", "thinking": "secret zebrafish"}, {"type": "text", "text": "visible"}])])
        self.assertEqual(self.texts(result), ["visible"])

    def test_sidechain_meta_compact_dropped(self):
        result = self.read([
            record("user", "keep lighthouse"),
            record("user", "sidechain walrus", isSidechain=True),
            record("user", "meta ibex", isMeta=True),
            record("user", "compact heron", isCompactSummary=True),
        ])
        self.assertEqual(self.texts(result), ["keep lighthouse"])
        self.assertEqual(result.skipped_records, 3)

    def test_markup_stripped(self):
        result = self.read([
            record("user", "<system-reminder>otter hidden</system-reminder>visible marmot"),
            record("user", "<local-command-stdout>badger out</local-command-stdout>after"),
            record("user", "<command-name>/clear</command-name><command-args>keep</command-args>"),
            record("assistant", "answer <system-reminder>unclosed otter"),
        ])
        self.assertEqual(self.texts(result), ["visible marmot", "after", "/clearkeep", "answer "])

    def origins(self, result):
        return [(t["text"], t["origin"], t["marked"]) for t in result.turns if t["role"] == "user"]

    def test_origin_kind_decides_first(self):
        result = self.read([
            record("user", "typed hedgehog", origin={"kind": "human"}, turnOrigin="human", promptSource="typed"),
            record("user", "<task-notification>finished pangolin</task-notification>",
                   origin={"kind": "task-notification"}, promptSource="system"),
            record("user", "report from a peer", origin={"kind": "future-kind"}),
            record("user", "human origin wins over a source", origin={"kind": "human"}, promptSource="sdk"),
        ])
        self.assertEqual(self.origins(result), [
            ("typed hedgehog", "human", True),
            ("<task-notification>finished pangolin</task-notification>", "machine", True),
            ("report from a peer", "machine", True),
            ("human origin wins over a source", "human", True),
        ])

    def test_queued_and_accepted_suggestion_are_human(self):
        result = self.read([
            record("user", "queued narwhal", promptSource="queued"),
            record("user", "suggested lemur", promptSource="suggestion_accepted"),
            record("user", "typed gecko", promptSource="typed"),
        ])
        self.assertEqual([o[1:] for o in self.origins(result)], [("human", True)] * 3)

    def test_machine_prompt_sources_and_turn_origins(self):
        result = self.read([
            record("user", "headless brief okapi", turnOrigin="sdk", promptSource="sdk"),
            record("user", "scheduled tapir", turnOrigin="scheduled"),
            record("user", "system source civet", promptSource="system"),
            record("user", "turn level human", turnOrigin="human"),
        ])
        self.assertEqual([o[1:] for o in self.origins(result)],
                         [("machine", True), ("machine", True), ("machine", True), ("human", True)])

    def test_wrapper_text_is_machine_even_when_turn_origin_is_human(self):
        result = self.read([
            record("user", "<bash-stdout>command output</bash-stdout>", turnOrigin="human"),
            record("user", "<system-reminder>injected</system-reminder>typed after a reminder", turnOrigin="human"),
            record("user", "<task-notification>done</task-notification>"),
            record("user", "[Request interrupted by user]"),
            record("user", "<command-name>/clear</command-name>"),
        ])
        self.assertEqual([o[1:] for o in self.origins(result)],
                         [("machine", False), ("human", True), ("machine", False), ("machine", False), ("human", False)])

    def test_unknown_marker_is_human_and_unmarked(self):
        result = self.read([
            record("user", "no marker at all"),
            record("user", "odd shapes", origin="text", turnOrigin=7, promptSource=["x"]),
            record("user", "origin without kind", origin={"name": "x"}),
        ])
        self.assertEqual([o[1:] for o in self.origins(result)], [("human", False)] * 3)

    def test_tool_result_only_turn_is_not_a_turn(self):
        result = self.read([
            record("user", [{"type": "tool_result", "content": "resultbody pelican"}]),
            record("user", "kept", origin={"kind": "human"}),
        ])
        self.assertEqual(self.texts(result), ["kept"])

    def test_assistant_turns_are_machine(self):
        result = self.read([record("assistant", "answer", origin={"kind": "human"})])
        self.assertEqual((result.turns[0]["origin"], result.turns[0]["marked"]), ("machine", True))

    def test_malformed_line_counted(self):
        result = self.read([record("user", "ok")], raw_lines=["{not json", "[1, 2]", "\xff"])
        self.assertEqual(result.malformed_lines, 3)
        self.assertEqual(len(result.turns), 1)

    def test_oversized_line_skipped_and_counted(self):
        path = os.path.join(self.tmp, "proj", "big.jsonl")
        write_jsonl(path, [record("user", "before")])
        with open(path, "ab") as fh:
            fh.write(b"x" * (claude.MAX_LINE_BYTES + 100) + b"\n")
            fh.write((json.dumps(record("user", "after")) + "\n").encode())
        result = claude.read(path)
        self.assertEqual(result.oversized_lines, 1)
        self.assertEqual(self.texts(result), ["before", "after"])

    def test_unknown_schema_large_file_unreadable(self):
        path = os.path.join(self.tmp, "proj", "odd.jsonl")
        write_jsonl(path, [{"kind": "other", "pad": "y" * 200}] * 100)
        self.assertGreater(os.path.getsize(path), claude.FAIL_CLOSED_BYTES)
        result = claude.read(path)
        self.assertTrue(result.unreadable)
        self.assertEqual(result.turns, [])

    def test_unknown_schema_small_file_not_unreadable(self):
        result = self.read([{"kind": "other"}])
        self.assertFalse(result.unreadable)

    def test_unicode_kept(self):
        result = self.read([record("user", "café naïve 日本語")])
        self.assertEqual(self.texts(result), ["café naïve 日本語"])

    def test_discover_sorted_and_missing_root(self):
        write_jsonl(os.path.join(self.tmp, "b", "2.jsonl"), [])
        write_jsonl(os.path.join(self.tmp, "a", "1.jsonl"), [])
        found = claude.discover(self.tmp)
        self.assertEqual([os.path.basename(p) for p in found], ["1.jsonl", "2.jsonl"])
        self.assertEqual(claude.discover(os.path.join(self.tmp, "none")), [])


class IndexTest(TempDirCase):
    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.tmp, "projects")
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(self.state)
        os.chmod(self.state, 0o700)
        self.first = os.path.join(self.root, "p1", "one.jsonl")
        self.second = os.path.join(self.root, "p2", "two.jsonl")
        write_jsonl(self.first, [record("user", "quokka sanctuary")])
        write_jsonl(self.second, [record("user", "lighthouse keeper")])
        self.conn = idx.open_for_index(self.state)
        self.addCleanup(self.conn.close)

    def run_index(self):
        return idx.index(self.conn, claude, self.root)

    def hits(self, word):
        return self.conn.execute(
            "SELECT COUNT(*) FROM turns_fts WHERE turns_fts MATCH ?", (cli.fts_query(word),)).fetchone()[0]

    def test_incremental_reindex(self):
        self.assertEqual(self.run_index(), {"reindexed": 2, "unchanged": 0, "removed": 0})
        self.assertEqual(self.run_index(), {"reindexed": 0, "unchanged": 2, "removed": 0})
        with open(self.first, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record("assistant", "wombat appended")) + "\n")
        self.assertEqual(self.run_index(), {"reindexed": 1, "unchanged": 1, "removed": 0})
        self.assertEqual(self.hits("wombat"), 1)
        self.assertEqual(idx.totals(self.conn)["turns"], 3)

    def test_old_schema_index_is_rebuilt_automatically(self):
        self.run_index()
        self.conn.execute("UPDATE meta SET value='1' WHERE key='schema_version'")
        self.conn.close()
        self.assertEqual(idx.stored_schema_version(self.state), "1")
        self.conn = idx.open_for_index(self.state)
        self.addCleanup(self.conn.close)
        self.assertEqual(idx.stored_schema_version(self.state), idx.SCHEMA_VERSION)
        self.assertEqual(idx.totals(self.conn)["turns"], 0)
        self.assertEqual(self.run_index(), {"reindexed": 2, "unchanged": 0, "removed": 0})
        self.assertEqual(idx.totals(self.conn)["user_human"], 2)

    def test_deleted_file_removed_and_not_found(self):
        self.run_index()
        self.assertEqual(self.hits("lighthouse"), 1)
        os.remove(self.second)
        self.assertEqual(self.run_index(), {"reindexed": 0, "unchanged": 1, "removed": 1})
        self.assertEqual(self.hits("lighthouse"), 0)

    def test_unreadable_file_listed(self):
        bad = os.path.join(self.root, "p3", "bad.jsonl")
        write_jsonl(bad, [{"kind": "other", "pad": "y" * 200}] * 100)
        self.run_index()
        self.assertEqual(idx.unreadable_paths(self.conn), [bad])
        self.assertEqual(idx.totals(self.conn)["unreadable"], 1)

    def test_state_files_private(self):
        mode = lambda p: os.stat(p).st_mode & 0o777
        self.assertEqual(mode(idx.db_path(self.state)), 0o600)
        cli.ensure_state_dir(self.state)
        self.assertEqual(mode(self.state), 0o700)

    def test_nasty_queries_never_raise_and_phrases_work(self):
        self.run_index()
        nasty = ['"', "a OR b", "NEAR(a b)", "(", ")", "text:foo", "*", "^", '"unclosed',
                 "quokka AND", "-quokka", "{x}", "a:b:c", "'", ";", "--", "NOT"]
        for query in nasty:
            match = cli.fts_query(query)
            if match:
                self.conn.execute("SELECT rowid FROM turns_fts WHERE turns_fts MATCH ?", (match,)).fetchall()
        self.assertEqual(cli.fts_query('"'), "")
        self.assertEqual(self.hits('"quokka sanctuary"'), 1)
        self.assertEqual(self.hits('"sanctuary quokka"'), 0)
        self.assertEqual(self.hits("quokka OR zzzz"), 0)


class ConfigTest(TempDirCase):
    def load(self, text):
        home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(home, ".config", "mnemosyne"), exist_ok=True)
        with open(os.path.join(home, ".config", "mnemosyne", "learn.json"), "w") as fh:
            fh.write(text)
        old = os.environ.get("HOME")
        os.environ["HOME"] = home
        try:
            return cli.load_config()
        finally:
            os.environ["HOME"] = old

    def test_valid_and_invalid_configs(self):
        self.assertEqual(self.load('{"harness": "claude"}')["harness"], "claude")
        for bad in ('{"harness": "nosuch"}', '{"extra": 1}', "{", '{"harness": "claude", "harness": "claude"}',
                    '{"transcripts_root": NaN}', "[]", '{"harness": "../x"}'):
            with self.assertRaises(cli.ConfigError, msg=bad):
                self.load(bad)

    def test_reads_the_legacy_learn_json_when_only_it_exists(self):
        # Given
        home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(home, ".config", "agent-home"))  # legacy agent-home
        with open(os.path.join(home, ".config", "agent-home", "learn.json"), "w") as fh:  # legacy agent-home
            fh.write('{"model": "legacy-model"}')
        old = os.environ.get("HOME")
        os.environ["HOME"] = home

        # When
        try:
            cfg = cli.load_config()
        finally:
            os.environ["HOME"] = old

        # Then
        self.assertEqual(cfg["model"], "legacy-model")
        self.assertFalse(os.path.exists(os.path.join(home, ".config", "mnemosyne")))

    def test_state_dir_inside_repo_refused(self):
        with self.assertRaises(cli.ConfigError):
            cli.check_state_dir(os.path.join(cli.REPO_ROOT, "kb", "learn", "state"))
        cli.check_state_dir(self.tmp)


class CliTest(TempDirCase):
    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.tmp, "home")
        self.projects = os.path.join(self.home, ".claude", "projects")
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(self.projects)

    def cli(self, *argv):
        saved = {key: os.environ.get(key) for key in ("HOME", "KB_LEARN_STATE", "XDG_STATE_HOME")}
        os.environ["HOME"] = self.home
        os.environ["KB_LEARN_STATE"] = self.state
        os.environ.pop("XDG_STATE_HOME", None)
        out, errout = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errout):
                try:
                    code = cli.main(list(argv))
                except SystemExit as exc:
                    code = exc.code
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        return code, out.getvalue(), errout.getvalue()

    def test_same_session_id_in_two_files_is_not_interleaved(self):
        write_jsonl(os.path.join(self.projects, "pa", "a.jsonl"),
                    [record("user", "first alpha"), record("assistant", "second alpha")])
        write_jsonl(os.path.join(self.projects, "pb", "b.jsonl"),
                    [record("user", "first beta"), record("assistant", "second beta")])
        self.assertEqual(self.cli("index")[0], 0)
        code, out, _ = self.cli("show", SESSION[:8])
        self.assertEqual(code, 0)
        lines = out.split("\n")
        self.assertEqual(sum(1 for line in lines if line.startswith("== ")), 2)
        self.assertEqual([line for line in lines if line.endswith(" alpha") or line.endswith(" beta")],
                         ["first alpha", "second alpha", "first beta", "second beta"])
        code, out, _ = self.cli("show", SESSION[:8], "--turn", "1", "--context", "0")
        self.assertEqual(out.count("#1 "), 2)
        self.assertNotIn("#0 ", out)

    def test_control_chars_in_metadata_stay_on_one_line(self):
        esc = "\x1b" + "[31m"
        rec = record("user", "marmot visible", sessionId="sid" + "\n#9 fake" + esc,
                     cwd="/w" + "\nfake project" + esc, timestamp="2026-03-01" + "\nfake ts" + esc)
        rec2 = record("assistant", [{"type": "tool_use", "name": "Tool" + "\nfake tool" + esc}],
                      sessionId=rec["sessionId"], cwd=rec["cwd"], timestamp=rec["timestamp"])
        write_jsonl(os.path.join(self.projects, "pa", "a.jsonl"), [rec, rec2])
        self.assertEqual(self.cli("index")[0], 0)
        code, out, _ = self.cli("search", "marmot")
        self.assertEqual(code, 0)
        self.assertEqual(len(out.rstrip("\n").split("\n")), 2)
        self.assertNotIn("\x1b", out)
        code, out, _ = self.cli("show", "sid")
        self.assertEqual(code, 0)
        self.assertEqual(out.count("\n"), 6)
        self.assertNotIn("\x1b", out)
        code, out, errout = self.cli("status")
        self.assertNotIn("\x1b", out + errout)

    def write_origin_fixture(self):
        write_jsonl(os.path.join(self.projects, "pa", "a.jsonl"), [
            record("user", "typed ocelot question", origin={"kind": "human"}),
            record("user", "queued ocelot followup", promptSource="queued"),
            record("user", "<task-notification>ocelot report</task-notification>",
                   origin={"kind": "task-notification"}),
            record("user", "headless ocelot brief", turnOrigin="sdk"),
            record("user", "unmarked ocelot note"),
            record("user", [{"type": "tool_result", "content": "ocelot body"}]),
            record("assistant", "assistant ocelot answer"),
        ])
        self.assertEqual(self.cli("index")[0], 0)

    def snippets(self, *argv):
        code, out, errout = self.cli("search", "ocelot", "--json", *argv)
        self.assertEqual(code, 0, errout)
        return sorted((h["role"], h["origin"]) for h in json.loads(out))

    def test_search_defaults_to_human_user_and_assistant_turns(self):
        self.write_origin_fixture()
        self.assertEqual(self.snippets(), [("assistant", "machine"), ("user", "human")] + [("user", "human")] * 2)
        self.assertEqual(self.snippets("--role", "user"), [("user", "human")] * 3)
        self.assertEqual(self.snippets("--role", "assistant"), [("assistant", "machine")])

    def test_include_machine_adds_machine_user_turns(self):
        self.write_origin_fixture()
        everything = [("assistant", "machine")] + [("user", "human")] * 3 + [("user", "machine")] * 2
        self.assertEqual(self.snippets("--include-machine"), everything)
        self.assertEqual(self.snippets("--include-machine", "--role", "user"), everything[1:])
        code, out, _ = self.cli("search", "report", "--include-machine")
        self.assertIn("user (machine)", out)
        self.assertEqual(self.cli("search", "report")[1], "")

    def test_show_marks_machine_turns(self):
        self.write_origin_fixture()
        code, out, _ = self.cli("show", SESSION[:8])
        self.assertEqual(code, 0)
        self.assertEqual(out.count("[machine]"), 2)

    def test_status_counts_by_origin(self):
        self.write_origin_fixture()
        code, out, _ = self.cli("status")
        self.assertEqual(code, 0)
        self.assertIn("user_human: 3\n", out)
        self.assertIn("user_machine: 2\n", out)
        self.assertIn("user_unmarked: 1\n", out)
        self.assertIn("turns: 6\n", out)

    def test_old_schema_index_search_asks_for_index_and_index_rebuilds(self):
        self.write_origin_fixture()
        conn = sqlite3.connect(os.path.join(self.state, "index.db"))
        conn.execute("UPDATE meta SET value='1' WHERE key='schema_version'")
        conn.commit()
        conn.close()
        code, _, errout = self.cli("search", "ocelot")
        self.assertEqual(code, 2)
        self.assertIn("kb-learn index", errout)
        code, out, errout = self.cli("index")
        self.assertEqual(code, 0, errout)
        self.assertIn("rebuilding", errout)
        self.assertIn("files_reindexed: 1", out)
        self.assertEqual(len(self.snippets()), 4)

    def test_search_database_error_exits_2(self):
        os.makedirs(self.state, mode=0o700)
        conn = sqlite3.connect(os.path.join(self.state, "index.db"))
        conn.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO meta VALUES('schema_version', ?)", (idx.SCHEMA_VERSION,))
        conn.commit()
        conn.close()
        code, out, errout = self.cli("search", "quokka")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("search failed", errout)

    def test_empty_json_search_prints_empty_list(self):
        write_jsonl(os.path.join(self.projects, "pa", "a.jsonl"), [record("user", "quokka")])
        self.cli("index")
        code, out, errout = self.cli("search", "nomatchword", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), [])
        self.assertIn("No results", errout)

    def test_corrupt_index_recovers_with_full(self):
        write_jsonl(os.path.join(self.projects, "pa", "a.jsonl"), [record("user", "quokka")])
        os.makedirs(self.state, mode=0o700)
        db = os.path.join(self.state, "index.db")
        with open(db, "wb") as fh:
            fh.write(b"this is not a database" * 50)
        code, _, errout = self.cli("index")
        self.assertEqual(code, 2)
        self.assertIn("index --full", errout)
        code, _, errout = self.cli("index", "--full")
        self.assertEqual(code, 0, errout)
        self.assertEqual(os.stat(db).st_mode & 0o777, 0o600)
        self.assertEqual(self.cli("search", "quokka")[0], 0)

    def test_state_dir_in_repo_refused_by_identity(self):
        link = os.path.join(self.tmp, "link")
        os.symlink(os.path.join(cli.REPO_ROOT, "kb"), link)
        with self.assertRaises(cli.ConfigError):
            cli.check_state_dir(os.path.join(link, "learn", "newstate"))
        self.state = os.path.join(link, "learn", "newstate")
        code, _, errout = self.cli("status")
        self.assertEqual(code, 2)
        self.assertIn("inside the mnemosyne repo", errout)
        self.assertFalse(os.path.exists(os.path.join(cli.REPO_ROOT, "kb", "learn", "newstate")))

    def test_state_dir_in_repo_refused_with_different_case(self):
        parent, name = os.path.split(cli.REPO_ROOT)
        variant = os.path.join(parent, name.swapcase())
        try:
            same = os.path.samefile(variant, cli.REPO_ROOT)
        except OSError:
            same = False
        if not same:
            self.skipTest("filesystem is case-sensitive")
        with self.assertRaises(cli.ConfigError):
            cli.check_state_dir(os.path.join(variant, "kb", "learn", "newstate"))

    def test_ensure_state_dir_creates_private_dirs_despite_umask(self):
        target = os.path.join(self.tmp, "outer", "inner")
        old = os.umask(0)
        try:
            cli.ensure_state_dir(target)
        finally:
            os.umask(old)
        self.assertEqual(os.stat(target).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(os.path.dirname(target)).st_mode & 0o777, 0o700)
        cli.ensure_state_dir(target)

    def test_ensure_state_dir_refuses_open_existing_dir(self):
        shared = os.path.join(self.tmp, "shared")
        os.mkdir(shared)
        os.chmod(shared, 0o755)
        with self.assertRaises(cli.ConfigError) as ctx:
            cli.ensure_state_dir(shared)
        self.assertIn("chmod 700", str(ctx.exception))
        self.assertEqual(os.stat(shared).st_mode & 0o777, 0o755)


if __name__ == "__main__":
    unittest.main()
