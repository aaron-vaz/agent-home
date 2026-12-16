"""Offline tests for the recall eval. Run: python3 -I kb/learn/evals/tests/test_recall.py

No test calls the network or the real claude: a fake claude on PATH returns scripted envelopes, and the token is a fake file.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import recall  # noqa: E402

review = recall.review
REPO_ROOT = recall.cli.REPO_ROOT

FORMATTER = "always run the formatter before committing code"
FORMATTER_TURN = "please " + FORMATTER + " in this repo"
PLAIN_ONE = "what does the helper return for empty input"
PLAIN_TWO = "thanks that is all for today"
HOLD_RULE = "never edit the generated lockfile by hand"
HOLD_TURN = "no, " + HOLD_RULE + " because the tool rewrites it"
HOLD_PLAIN = "show me the diff of the last commit please"


def write_jsonl(path, records):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


def write_json(path, value):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(value, fh)


def write_case(cases_dir, name, split, kind, humans, corrections=(), extras=(), rules=None):
    """A case with alternating human and assistant turns: human number n is model turn 2n+1."""
    folder = os.path.join(cases_dir, name)
    session = "5ca1e000-0000-4000-8000-%012d" % (sum(ord(c) for c in name) * 7919)
    records = []
    for n, text in enumerate(humans):
        for role, body, extra in (("user", text, {"origin": {"kind": "human"}}),
                                  ("assistant", "assistant reply number %d with plain words" % n, {})):
            rec = {"type": role, "sessionId": session, "cwd": "/work/alpha", "timestamp": "2026-03-01T10:%02d:00Z" % (n % 60),
                   "message": {"role": role, "content": body}}
            rec.update(extra)
            records.append(rec)
    write_jsonl(os.path.join(folder, "transcript.jsonl"), records)
    labels = {"split": split, "kind": kind,
              "corrections": [{"turn_text_contains": c, "rule": "note"} for c in corrections]}
    if extras:
        labels["allowed_extras"] = list(extras)
    write_json(os.path.join(folder, "labels.json"), labels)
    if rules is not None:
        write_json(os.path.join(folder, "rules.json"), {"rules": rules})
    return folder


def make_cases(cases_dir):
    write_case(cases_dir, "dev-pos", "dev", "positive", [FORMATTER_TURN, PLAIN_TWO], [FORMATTER])
    write_case(cases_dir, "dev-neg", "dev", "negative", [PLAIN_ONE, PLAIN_TWO])
    write_case(cases_dir, "hold-pos", "holdout", "positive", [HOLD_TURN, PLAIN_TWO], [HOLD_RULE])
    write_case(cases_dir, "hold-neg", "holdout", "negative", [HOLD_PLAIN, PLAIN_TWO])


def proposal(turn, quote, slug="formatter-before-commit", **over):
    base = {
        "type": "feedback", "title": "Run the formatter before each commit", "slug": slug,
        "description": "When committing code in a repo that has a formatter",
        "why": "The person asked for it.", "how_to_apply": "Run the formatter and stage its changes.",
        "suggested_store": "private", "evidence": [{"turn": turn, "quote": quote}],
    }
    base.update(over)
    return base


def envelope(proposals, cost=0.01):
    body = {"is_error": False, "subtype": "success", "result": proposals if isinstance(proposals, str) else json.dumps(proposals)}
    if cost is not None:
        body["total_cost_usd"] = cost
    return json.dumps(body)


# The first scripted .match file whose text is in the prompt decides the answer. exit codes come from NN.exit.
FAKE_CLAUDE = """#!/bin/sh
printf '%s\\n' "$@" > "$FAKE/argv"
echo called >> "$FAKE/calls"
input=$(cat)
for f in "$FAKE"/*.match; do
  [ -e "$f" ] || continue
  if printf '%s' "$input" | grep -qF -- "$(cat "$f")"; then
    base=$(printf '%s' "$f" | sed 's/[.]match$//')
    cat "$base.out"
    if [ -e "$base.exit" ]; then exit "$(cat "$base.exit")"; fi
    exit 0
  fi
done
cat "$FAKE/default.out"
"""


class EvalCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.config_dir = os.path.join(self.tmp, "evals-config")
        self.cases_dir = os.path.join(self.tmp, "cases")
        self.fake = os.path.join(self.tmp, "fake")
        self.bin = os.path.join(self.tmp, "bin")
        for path in (self.home, self.config_dir, self.cases_dir, self.fake, self.bin):
            os.makedirs(path)
        make_cases(self.cases_dir)
        patcher = mock.patch.dict(os.environ, {
            "HOME": self.home, "AGENT_EVALS_CONFIG_DIR": self.config_dir, "FAKE": self.fake,
            "PATH": self.bin + os.pathsep + "/usr/bin" + os.pathsep + "/bin"})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("KB_LEARN_CHILD", None)
        os.environ.pop("KB_ROOT", None)
        with open(os.path.join(self.bin, "claude"), "w") as fh:
            fh.write(FAKE_CLAUDE)
        os.chmod(os.path.join(self.bin, "claude"), 0o755)
        self.write_token()
        self.default(envelope([]))
        self.scripted = 0

    def write_token(self, mode=0o600):
        path = os.path.join(self.config_dir, "claude-token")
        with open(path, "w") as fh:
            fh.write("fake-token-value\n")
        os.chmod(path, mode)

    def default(self, text):
        with open(os.path.join(self.fake, "default.out"), "w") as fh:
            fh.write(text)

    def script(self, match, text, exit_code=None):
        self.scripted += 1
        base = os.path.join(self.fake, "%02d" % self.scripted)
        for suffix, body in ((".match", match), (".out", text), (".exit", None if exit_code is None else str(exit_code))):
            if body is not None:
                with open(base + suffix, "w") as fh:
                    fh.write(body)

    def calls(self):
        try:
            with open(os.path.join(self.fake, "calls")) as fh:
                return len(fh.read().split())
        except OSError:
            return 0

    def run_eval(self, *argv):
        out, errout = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errout):
            try:
                code = recall.main(list(argv))
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), errout.getvalue()

    def run_real(self, *argv):
        return self.run_eval("run", "--cases-dir", self.cases_dir, *argv)

    def good_scripts(self):
        self.script(FORMATTER_TURN, envelope([proposal(1, FORMATTER)]))
        self.script(HOLD_TURN, envelope([proposal(1, HOLD_RULE, slug="no-lockfile-edits")]))

    def results(self):
        folder = os.path.join(self.config_dir, "results")
        names = sorted(n for n in os.listdir(folder) if n.startswith("learn-")) if os.path.isdir(folder) else []
        loaded = []
        for name in names:
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                loaded.append((os.path.join(folder, name), json.load(fh)))
        return loaded


class LoadTest(EvalCase):
    def load(self):
        return recall.load_cases(self.cases_dir)

    def labels_path(self, name):
        return os.path.join(self.cases_dir, name, "labels.json")

    def change_labels(self, name, **over):
        with open(self.labels_path(name)) as fh:
            data = json.load(fh)
        data.update(over)
        write_json(self.labels_path(name), data)

    def reset_cases(self):
        shutil.rmtree(self.cases_dir)
        os.makedirs(self.cases_dir)
        make_cases(self.cases_dir)

    def test_the_shipped_cases_load_and_are_balanced(self):
        cases = recall.load_cases()
        self.assertGreaterEqual(len(cases), 24)
        for split in recall.SPLITS:
            self.assertEqual(sum(1 for c in cases if c.split == split), len(cases) // 2)
            for kind in recall.KINDS:
                self.assertTrue(any(c.split == split and c.kind == kind for c in cases), (split, kind))
        self.assertTrue(any(c.existing for c in cases))

    def test_valid_cases_load(self):
        cases = self.load()
        self.assertEqual([c.name for c in cases], ["dev-neg", "dev-pos", "hold-neg", "hold-pos"])
        positive = [c for c in cases if c.name == "dev-pos"][0]
        self.assertEqual(len(positive.corrections), 1)
        self.assertEqual(sorted(positive.corrections[0]["idxs"]), [0])

    def test_bad_labels_are_refused(self):
        bad = {
            "a label that matches no human turn": {"corrections": [{"turn_text_contains": "not in any turn at all", "rule": "x"}]},
            "a label that is too short": {"corrections": [{"turn_text_contains": "format", "rule": "x"}]},
            "an unknown key": {"surprise": 1},
            "an unknown split": {"split": "train"},
            "an unknown kind": {"kind": "neutral"},
            "a positive case without corrections": {"corrections": []},
            "a correction without a rule note": {"corrections": [{"turn_text_contains": FORMATTER}]},
            "an update_of without a rule": {"allowed_extras": [{"turn_text_contains": PLAIN_TWO, "update_of": "some-rule"}]},
        }
        for label, over in bad.items():
            with self.subTest(label):
                self.reset_cases()
                self.change_labels("dev-pos", **over)
                with self.assertRaises(recall.EvalError):
                    self.load()

    def test_a_negative_case_with_corrections_is_refused(self):
        self.change_labels("dev-neg", corrections=[{"turn_text_contains": PLAIN_ONE, "rule": "x"}])
        with self.assertRaises(recall.EvalError):
            self.load()

    def test_a_label_on_an_assistant_turn_is_refused(self):
        self.change_labels("dev-pos", corrections=[{"turn_text_contains": "assistant reply number 0", "rule": "x"}])
        with self.assertRaises(recall.EvalError) as ctx:
            self.load()
        self.assertIn("no human turn", str(ctx.exception))

    def test_a_label_on_a_machine_turn_is_refused(self):
        path = os.path.join(self.cases_dir, "dev-pos", "transcript.jsonl")
        with open(path) as fh:
            session = json.loads(fh.readline())["sessionId"]
        with open(path, "a") as fh:
            fh.write(json.dumps({"type": "user", "sessionId": session, "cwd": "/w",
                                 "timestamp": "2026-03-01T11:00:00Z", "origin": {"kind": "task-notification"},
                                 "message": {"role": "user", "content": "machine says never ever do that again"}}) + "\n")
        self.change_labels("dev-pos", corrections=[{"turn_text_contains": "never ever do that again", "rule": "x"}])
        with self.assertRaises(recall.EvalError):
            self.load()

    def test_a_missing_transcript_or_labels_file_is_refused(self):
        os.remove(os.path.join(self.cases_dir, "dev-pos", "transcript.jsonl"))
        with self.assertRaises(recall.EvalError) as ctx:
            self.load()
        self.assertIn("transcript.jsonl is missing", str(ctx.exception))
        self.reset_cases()
        os.remove(self.labels_path("dev-pos"))
        with self.assertRaises(recall.EvalError) as ctx:
            self.load()
        self.assertIn("labels.json is missing", str(ctx.exception))

    def test_a_split_imbalance_is_refused(self):
        write_case(self.cases_dir, "dev-extra", "dev", "negative", [PLAIN_ONE, PLAIN_TWO])
        with self.assertRaises(recall.EvalError) as ctx:
            self.load()
        self.assertIn("split imbalance", str(ctx.exception))

    def test_a_split_without_both_kinds_is_refused(self):
        self.change_labels("dev-neg", split="holdout")
        self.change_labels("hold-pos", split="dev")
        with self.assertRaises(recall.EvalError):
            self.load()

    def test_rules_and_update_of_are_checked(self):
        write_json(os.path.join(self.cases_dir, "dev-neg", "rules.json"), {"rules": [{"slug": "Bad Slug", "description": "x"}]})
        with self.assertRaises(recall.EvalError):
            self.load()
        write_json(os.path.join(self.cases_dir, "dev-neg", "rules.json"), {"rules": [{"slug": "known-rule", "description": "A known rule"}]})
        self.change_labels("dev-neg", allowed_extras=[{"turn_text_contains": PLAIN_ONE, "update_of": "known-rule"}])
        self.assertEqual(len(self.load()[0].existing), 1)
        self.change_labels("dev-neg", allowed_extras=[{"turn_text_contains": PLAIN_ONE, "update_of": "other-rule"}])
        with self.assertRaises(recall.EvalError):
            self.load()

    def test_a_case_cut_by_the_input_cap_is_refused(self):
        humans = ["filler turn number %d " % n + "word " * 1400 for n in range(30)] + [FORMATTER_TURN]
        write_case(self.cases_dir, "dev-pos", "dev", "positive", humans, [FORMATTER])
        with self.assertRaises(recall.EvalError) as ctx:
            self.load()
        self.assertIn("input cap", str(ctx.exception))


class ScoreTest(EvalCase):
    def case(self, name):
        return [c for c in recall.load_cases(self.cases_dir) if c.name == name][0]

    def staged(self, quote, idx=0, **over):
        item = {"slug": "some-rule", "title": "Some rule", "kind": "new", "existing_slug": None,
                "evidence": [{"turn": idx + 1, "idx": idx, "quote": quote}]}
        item.update(over)
        return item

    def test_a_proposal_on_the_labeled_turn_is_a_hit(self):
        case = self.case("dev-pos")
        score = recall.score_proposals(case, [self.staged(FORMATTER)])
        self.assertEqual((score["matched"], score["proposals"], score["anchored"], score["false_positives"]), ([0], 1, 1, 0))

    def test_no_proposal_on_a_positive_case_is_a_miss(self):
        case = self.case("dev-pos")
        score = recall.score_proposals(case, [])
        self.assertEqual((score["matched"], score["proposals"]), ([], 0))

    def test_a_proposal_on_another_turn_is_a_false_positive_and_a_miss(self):
        case = self.case("dev-pos")
        score = recall.score_proposals(case, [self.staged(PLAIN_TWO, idx=2)])
        self.assertEqual((score["matched"], score["false_positives"], score["anchored"]), ([], 1, 0))

    def test_an_allowed_extra_is_anchored_but_matches_no_label(self):
        write_case(self.cases_dir, "dev-pos", "dev", "positive", [PLAIN_ONE, FORMATTER_TURN], [FORMATTER],
                   extras=[{"turn_text_contains": PLAIN_ONE}])
        case = self.case("dev-pos")
        score = recall.score_proposals(case, [self.staged(PLAIN_ONE, idx=0)])
        self.assertEqual((score["matched"], score["anchored"], score["false_positives"]), ([], 1, 0))

    def test_a_proposal_on_a_negative_case_is_a_false_positive(self):
        case = self.case("dev-neg")
        score = recall.score_proposals(case, [self.staged(PLAIN_ONE)])
        self.assertEqual((score["false_positives"], score["anchored"]), (1, 0))
        entry = {"kind": "negative", "corrections": 0}
        self.assertEqual(recall.case_value(entry, score), 0.0)
        self.assertEqual(recall.case_value(entry, recall.score_proposals(case, [])), 1.0)

    def test_a_retracted_correction_is_negative_and_a_proposal_on_it_is_wrong(self):
        humans = ["always squash the commits before you push", "forget that, it was for another repo", PLAIN_TWO]
        write_case(self.cases_dir, "dev-neg", "dev", "negative", humans)
        case = self.case("dev-neg")
        score = recall.score_proposals(case, [self.staged("always squash the commits before you push")])
        self.assertEqual(score["false_positives"], 1)

    def test_an_update_extra_counts_only_for_an_update_of_that_rule(self):
        rules = [{"slug": "known-rule", "description": "A known rule"}]
        write_case(self.cases_dir, "dev-neg", "dev", "negative", [FORMATTER_TURN, PLAIN_TWO],
                   extras=[{"turn_text_contains": FORMATTER, "update_of": "known-rule"}], rules=rules)
        case = self.case("dev-neg")
        as_update = self.staged(FORMATTER, kind="update", existing_slug="known-rule")
        as_new = self.staged(FORMATTER)
        as_other = self.staged(FORMATTER, kind="update", existing_slug="other-rule")
        self.assertEqual(recall.score_proposals(case, [as_update])["false_positives"], 0)
        self.assertEqual(recall.score_proposals(case, [as_new])["false_positives"], 1)
        self.assertEqual(recall.score_proposals(case, [as_other])["false_positives"], 1)

    def test_a_quote_that_is_not_in_the_turn_does_not_anchor(self):
        case = self.case("dev-pos")
        score = recall.score_proposals(case, [self.staged("words that the person never wrote here")])
        self.assertEqual((score["matched"], score["false_positives"]), ([], 1))

    def test_a_quote_on_an_assistant_turn_does_not_anchor(self):
        case = self.case("dev-pos")
        score = recall.score_proposals(case, [self.staged("assistant reply number 0 with plain words", idx=1)])
        self.assertEqual(score["false_positives"], 1)


def entry(kind, corrections, runs):
    return {"split": "dev", "kind": kind, "corrections": corrections, "labels": ["x"] * corrections, "runs": runs}


def run_record(number, matched=(), proposals=0, fp=0, valid=True):
    if not valid:
        return {"run": number, "valid": False, "error": "schema: bad"}
    return {"run": number, "valid": True, "matched": list(matched), "proposals": proposals,
            "anchored": proposals - fp, "false_positives": fp}


class SummaryTest(unittest.TestCase):
    def test_means_spread_flips_and_invalid_runs(self):
        cases = {
            "pos": entry("positive", 2, [run_record(1, [0, 1], 2), run_record(2, [0], 2, fp=1), run_record(3, [0, 1], 2)]),
            "neg": entry("negative", 0, [run_record(1), run_record(2, proposals=1, fp=1), run_record(3, valid=False)]),
        }
        summary = recall.summarise(cases, 3)
        self.assertEqual(cases["pos"]["scores"], [1.0, 0.5, 1.0])
        self.assertTrue(cases["pos"]["flip"])
        self.assertTrue(cases["neg"]["flip"])
        self.assertEqual(summary["invalid"], 1)
        self.assertEqual(summary["flip_cases"], ["neg", "pos"])
        self.assertEqual([round(p["recall"], 3) for p in summary["per_run"]], [1.0, 0.5, 1.0])
        self.assertAlmostEqual(summary["mean_recall"], 2.5 / 3)
        self.assertGreater(summary["std_recall"], 0)
        self.assertEqual(summary["per_run"][2]["invalid"], 1)
        self.assertEqual(summary["per_run"][2]["negatives"], 0)

    def test_invalid_runs_are_not_misses(self):
        cases = {"pos": entry("positive", 1, [run_record(1, [0], 1), run_record(2, valid=False)])}
        summary = recall.summarise(cases, 2)
        self.assertEqual(cases["pos"]["valid_runs"], 1)
        self.assertEqual(cases["pos"]["hit_rate"], 1.0)
        self.assertEqual(summary["mean_recall"], 1.0)
        self.assertEqual(summary["invalid"], 1)

    def test_precision_is_left_out_of_a_run_with_no_proposals(self):
        cases = {"pos": entry("positive", 1, [run_record(1, [], 0), run_record(2, [0], 1)])}
        summary = recall.summarise(cases, 2)
        self.assertIsNone(summary["per_run"][0]["precision"])
        self.assertEqual(summary["mean_precision"], 1.0)
        self.assertIsNone(summary["std_precision"])

    def test_identical_runs_do_not_flip(self):
        cases = {"pos": entry("positive", 1, [run_record(1, [0], 1), run_record(2, [0], 1)])}
        recall.summarise(cases, 2)
        self.assertFalse(cases["pos"]["flip"])


class PlanTest(EvalCase):
    def test_the_plan_without_yes_calls_nothing_and_writes_nothing(self):
        code, out, errout = self.run_real("--runs", "3")
        self.assertEqual(code, 0, errout)
        self.assertIn("2 cases x 3 runs = 6 calls", out)
        self.assertIn("worst-case cost: USD 3.00", out)
        self.assertIn("plan only", out)
        self.assertEqual(self.calls(), 0)
        self.assertFalse(os.path.exists(os.path.join(self.config_dir, "results")))

    def test_holdout_without_yes_is_refused_and_calls_nothing(self):
        for argv in (["--split", "holdout"], ["--split", "all"], ["--case", "hold-pos"], ["--case", "dev-pos", "hold-neg"]):
            with self.subTest(argv):
                code, out, errout = self.run_real(*argv)
                self.assertEqual(code, 2, out)
                self.assertIn("holdout", errout)
                self.assertIn("final measurement only", errout)
                self.assertEqual(self.calls(), 0)
                self.assertEqual(self.results(), [])

    def test_list_shows_the_cases(self):
        code, out, _ = self.run_eval("list", "--cases-dir", self.cases_dir)
        self.assertEqual(code, 0)
        for name in ("dev-pos", "dev-neg", "hold-pos", "hold-neg"):
            self.assertIn(name, out)

    def test_an_unknown_case_is_a_usage_error(self):
        code, _, errout = self.run_real("--case", "nope")
        self.assertEqual(code, 1)
        self.assertIn("unknown case", errout)

    def test_a_reviewer_child_is_refused(self):
        with mock.patch.dict(os.environ, {review.CHILD_ENV: "1"}):
            code, _, errout = self.run_real("--yes")
        self.assertEqual(code, 2)
        self.assertIn("reviewer child", errout)
        self.assertEqual(self.calls(), 0)


class RunTest(EvalCase):
    def test_a_missing_or_loose_token_stops_before_any_call(self):
        os.remove(os.path.join(self.config_dir, "claude-token"))
        code, _, errout = self.run_real("--yes")
        self.assertEqual(code, 2)
        self.assertIn("token file missing", errout)
        self.write_token(mode=0o644)
        code, _, errout = self.run_real("--yes")
        self.assertEqual(code, 2)
        self.assertIn("chmod 600", errout)
        self.assertEqual(self.calls(), 0)

    def test_a_perfect_dev_run_scores_one(self):
        self.good_scripts()
        code, out, errout = self.run_real("--yes", "--runs", "2")
        self.assertEqual(code, 0, out + errout)
        self.assertEqual(self.calls(), 4)
        (path, report), = self.results()
        self.assertEqual(report["summary"]["mean_recall"], 1.0)
        self.assertEqual(report["summary"]["mean_precision"], 1.0)
        self.assertEqual(report["summary"]["invalid"], 0)
        self.assertEqual(report["summary"]["flip_cases"], [])
        self.assertTrue(report["completed"])
        self.assertEqual(sorted(report["cases"]), ["dev-neg", "dev-pos"])
        self.assertEqual(report["planned_calls"], 4)
        self.assertAlmostEqual(report["worst_case_usd"], 2.0)
        self.assertAlmostEqual(report["actual_cost_usd"], 0.04)
        self.assertEqual(report["prompt_sha256"], hashlib.sha256(review.SYSTEM_PROMPT.encode("utf-8")).hexdigest())
        self.assertEqual(report["prompt_source"], "builtin")
        self.assertRegex(report["commit"], r"^([0-9a-f]{40}|unknown)$")
        self.assertIn("mean recall", out)
        self.assertIn(path, out)

    def test_a_miss_and_a_false_positive_lower_the_scores(self):
        self.script(FORMATTER_TURN, envelope([]))
        self.script(PLAIN_ONE, envelope([proposal(1, PLAIN_ONE)]))
        code, out, _ = self.run_real("--yes", "--runs", "1")
        self.assertEqual(code, 0)
        (_, report), = self.results()
        self.assertEqual(report["summary"]["mean_recall"], 0.0)
        self.assertEqual(report["summary"]["mean_precision"], 0.0)
        self.assertEqual(report["cases"]["dev-neg"]["hit_rate"], 0.0)
        self.assertIn("miss: dev-pos", out)

    def test_results_are_private_and_outside_the_repo(self):
        self.good_scripts()
        self.run_real("--yes", "--runs", "1")
        (path, _), = self.results()
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode), 0o700)
        self.assertEqual(os.path.dirname(os.path.dirname(os.path.realpath(path))), os.path.realpath(self.config_dir))
        self.assertFalse(os.path.realpath(path).startswith(os.path.realpath(REPO_ROOT) + os.sep))
        self.assertRegex(os.path.basename(path), r"^learn-[0-9]{8}T[0-9]{6}Z-sonnet(-[0-9]+)?\.json$")

    def test_a_config_dir_inside_the_repo_is_refused(self):
        inside = os.path.join(REPO_ROOT, "kb", "learn", "evals", "tmp-config-should-not-exist")
        self.addCleanup(shutil.rmtree, inside, True)
        code, _, errout = self.run_real("--yes", "--config-dir", inside)
        self.assertEqual(code, 2)
        self.assertIn("inside the agent-home repo", errout)
        self.assertFalse(os.path.exists(inside))
        self.assertEqual(self.calls(), 0)
        with mock.patch.dict(os.environ, {"AGENT_EVALS_CONFIG_DIR": inside}):
            code, _, _ = self.run_real("--yes")
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(inside))

    def test_the_prompt_file_replaces_the_system_prompt(self):
        prompt = "Experimental reviewer prompt for one run only."
        path = os.path.join(self.tmp, "prompt.txt")
        with open(path, "w") as fh:
            fh.write(prompt)
        self.good_scripts()
        code, _, errout = self.run_real("--yes", "--runs", "1", "--prompt-file", path)
        self.assertEqual(code, 0, errout)
        with open(os.path.join(self.fake, "argv")) as fh:
            argv = fh.read().split("\n")
        self.assertEqual(argv[argv.index("--system-prompt") + 1], prompt)
        (_, report), = self.results()
        self.assertEqual(report["prompt_sha256"], hashlib.sha256(prompt.encode("utf-8")).hexdigest())
        self.assertEqual(report["prompt_source"], "file")

    def test_the_default_prompt_is_the_production_prompt(self):
        self.good_scripts()
        self.run_real("--yes", "--runs", "1")
        with open(os.path.join(self.fake, "argv")) as fh:
            self.assertIn(review.SYSTEM_PROMPT, fh.read())

    def test_an_empty_prompt_file_is_refused(self):
        path = os.path.join(self.tmp, "empty.txt")
        open(path, "w").close()
        code, _, _ = self.run_real("--yes", "--prompt-file", path)
        self.assertEqual(code, 1)
        self.assertEqual(self.calls(), 0)

    def test_the_model_flag_reaches_the_runner(self):
        self.good_scripts()
        self.run_real("--yes", "--runs", "1", "--model", "haiku")
        with open(os.path.join(self.fake, "argv")) as fh:
            argv = fh.read().split("\n")
        self.assertEqual(argv[argv.index("--model") + 1], "haiku")
        (path, report), = self.results()
        self.assertEqual(report["model"], "haiku")
        self.assertIn("-haiku", path)

    def test_a_schema_failure_is_invalid_not_a_miss(self):
        self.script(FORMATTER_TURN, envelope([proposal(1, FORMATTER)]))
        self.script(PLAIN_ONE, envelope("this is not json"))
        code, out, _ = self.run_real("--yes", "--runs", "2")
        self.assertEqual(code, 0)
        (_, report), = self.results()
        self.assertEqual(report["summary"]["invalid"], 2)
        self.assertEqual(report["cases"]["dev-neg"]["valid_runs"], 0)
        self.assertIsNone(report["cases"]["dev-neg"]["hit_rate"])
        self.assertEqual(report["summary"]["mean_recall"], 1.0)
        self.assertIn("invalid: dev-neg run 1: schema", out)

    def test_a_dropped_proposal_is_counted_apart_from_the_scores(self):
        self.script(FORMATTER_TURN, envelope([proposal(1, "words that the person never wrote anywhere")]))
        self.run_real("--yes", "--runs", "1")
        (_, report), = self.results()
        run = report["cases"]["dev-pos"]["runs"][0]
        self.assertEqual((run["proposals"], run["dropped"], run["matched"]), (0, 1, []))

    def test_three_runner_failures_in_a_row_stop_the_run_and_keep_the_results(self):
        self.default("")
        self.script(PLAIN_TWO, "", exit_code=3)
        code, out, _ = self.run_real("--yes", "--runs", "3")
        self.assertEqual(code, 2)
        self.assertEqual(self.calls(), 3)
        (_, report), = self.results()
        self.assertFalse(report["completed"])
        self.assertIn("3 failed calls in a row", report["stop_reason"])
        self.assertEqual(report["completed_calls"], 3)
        self.assertIn("stopped early", out)

    def test_an_auth_failure_stops_the_run_at_once(self):
        self.script(PLAIN_TWO, json.dumps({"is_error": True, "api_error_status": 401, "result": "invalid token"}), exit_code=1)
        code, _, _ = self.run_real("--yes", "--runs", "3")
        self.assertEqual(code, 2)
        self.assertEqual(self.calls(), 1)
        (_, report), = self.results()
        self.assertIn("auth", report["stop_reason"])
        self.assertNotIn("fake-token-value", json.dumps(report))

    def test_each_case_runs_in_a_fresh_state_dir_outside_the_repo(self):
        self.good_scripts()
        seen = []
        original = recall.stage_case

        def spy(case, work):
            state = original(case, work)
            seen.append(state)
            return state

        with mock.patch.object(recall, "stage_case", spy):
            self.run_real("--yes", "--runs", "2")
        self.assertEqual(len(seen), 4)
        self.assertEqual(len(set(seen)), 4)
        for state in seen:
            self.assertFalse(os.path.realpath(state).startswith(os.path.realpath(REPO_ROOT) + os.sep))
            self.assertFalse(os.path.exists(state))


class HoldoutTest(EvalCase):
    def test_a_holdout_run_is_logged_with_the_prompt_hash(self):
        self.good_scripts()
        code, out, errout = self.run_real("--split", "holdout", "--yes", "--runs", "1")
        self.assertEqual(code, 0, out + errout)
        self.assertIn("final measurement only", errout)
        log = os.path.join(self.config_dir, "results", recall.HOLDOUT_LOG)
        self.assertEqual(stat.S_IMODE(os.stat(log).st_mode), 0o600)
        with open(log) as fh:
            lines = [json.loads(line) for line in fh]
        self.assertEqual([l["event"] for l in lines], ["start", "end"])
        for line in lines:
            self.assertEqual(line["prompt_sha256"], hashlib.sha256(review.SYSTEM_PROMPT.encode("utf-8")).hexdigest())
            self.assertEqual(line["cases"], ["hold-neg", "hold-pos"])
            self.assertIn("commit", line)
        self.assertEqual(lines[1]["mean_recall"], 1.0)
        self.assertTrue(lines[1]["completed"])
        self.run_real("--case", "hold-pos", "--yes", "--runs", "1")
        with open(log) as fh:
            self.assertEqual(len(fh.readlines()), 4)

    def test_a_dev_run_writes_no_holdout_log(self):
        self.good_scripts()
        self.run_real("--yes", "--runs", "1")
        self.assertFalse(os.path.exists(os.path.join(self.config_dir, "results", recall.HOLDOUT_LOG)))

    def test_the_all_split_runs_both_and_logs_the_holdout_cases(self):
        self.good_scripts()
        code, _, errout = self.run_real("--split", "all", "--yes", "--runs", "1")
        self.assertEqual(code, 0, errout)
        self.assertEqual(self.calls(), 4)
        with open(os.path.join(self.config_dir, "results", recall.HOLDOUT_LOG)) as fh:
            self.assertEqual(len(fh.readlines()), 2)


def report_with(scores_by_case, recall_mean, recall_std, precision_mean=1.0, precision_std=0.0, prompt="a" * 64):
    cases = {}
    for name, scores in scores_by_case.items():
        mean = sum(scores) / float(len(scores)) if scores else None
        cases[name] = {"hit_rate": mean, "scores": scores}
    return {"tool": recall.RESULT_TOOL, "version": recall.RESULT_VERSION, "model": "sonnet", "prompt_sha256": prompt,
            "cases": cases, "summary": {"mean_recall": recall_mean, "std_recall": recall_std,
                                        "mean_precision": precision_mean, "std_precision": precision_std}}


class CompareTest(EvalCase):
    def test_a_move_inside_the_baseline_spread_is_noise(self):
        base = report_with({"a": [1.0, 0.0, 1.0], "b": [1.0, 1.0, 1.0], "c": [0.5, 0.5], "d": [1.0]}, 0.8, 0.1)
        cand = report_with({"a": [1.0, 1.0, 0.0], "b": [0.5, 0.5, 0.5], "c": [1.0, 1.0], "d": [0.0]}, 0.85, 0.1, precision_mean=0.9)
        result = recall.compare_reports(base, cand)
        rows = dict((r["case"], r) for r in result["cases"])
        self.assertEqual(rows["a"]["verdict"], "same")
        self.assertEqual(rows["b"]["verdict"], "signal")
        self.assertEqual(rows["c"]["verdict"], "signal")
        self.assertEqual(rows["d"]["verdict"], "unknown")
        self.assertEqual(result["overall"]["recall"]["verdict"], "noise")
        self.assertEqual(result["overall"]["precision"]["verdict"], "signal")

    def test_a_noisy_baseline_case_absorbs_a_small_delta(self):
        base = report_with({"a": [1.0, 0.9, 1.0, 0.9]}, 0.95, 0.05)
        same = report_with({"a": [0.9, 1.0, 0.9, 1.0]}, 0.95, 0.05)
        self.assertEqual(recall.compare_reports(base, same)["cases"][0]["verdict"], "same")
        small = report_with({"a": [1.0, 1.0, 1.0, 0.9]}, 0.975, 0.05)
        self.assertEqual(recall.compare_reports(base, small)["cases"][0]["verdict"], "noise")
        self.assertEqual(recall.compare_reports(base, small)["overall"]["recall"]["verdict"], "noise")
        large = report_with({"a": [0.5, 0.5, 0.5, 0.5]}, 0.5, 0.05)
        self.assertEqual(recall.compare_reports(base, large)["cases"][0]["verdict"], "signal")
        self.assertEqual(recall.compare_reports(base, large)["overall"]["recall"]["verdict"], "signal")

    def test_compare_prints_a_table_from_two_results_files(self):
        base = report_with({"a": [1.0, 0.0, 1.0]}, 0.8, 0.1)
        cand = report_with({"a": [1.0, 1.0, 1.0]}, 0.9, 0.1, prompt="b" * 64)
        paths = []
        for n, data in enumerate((base, cand)):
            paths.append(os.path.join(self.tmp, "r%d.json" % n))
            write_json(paths[-1], data)
        code, out, _ = self.run_eval("compare", paths[0], paths[1])
        self.assertEqual(code, 0)
        self.assertIn("noise", out)
        self.assertIn("mean recall", out)

    def test_compare_refuses_a_file_that_is_not_a_results_file(self):
        path = os.path.join(self.tmp, "other.json")
        write_json(path, {"tool": "something-else"})
        code, _, errout = self.run_eval("compare", path, path)
        self.assertEqual(code, 1)
        self.assertIn("not a kb-learn recall results file", errout)


if __name__ == "__main__":
    unittest.main()
