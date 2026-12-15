"""Unit tests for kb/learn. Run: python3 -I kb/learn/tests/test_learn.py"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import json  # noqa: E402
import shutil  # noqa: E402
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
        os.makedirs(os.path.join(home, ".config", "agent-home"), exist_ok=True)
        with open(os.path.join(home, ".config", "agent-home", "learn.json"), "w") as fh:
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

    def test_state_dir_inside_repo_refused(self):
        with self.assertRaises(cli.ConfigError):
            cli.check_state_dir(os.path.join(cli.REPO_ROOT, "kb", "learn", "state"))
        cli.check_state_dir(self.tmp)


if __name__ == "__main__":
    unittest.main()
