"""Offline tests for the judge eval. Run: python3 -I kb/learn/evals/tests/test_judge_eval.py

No test calls the network or the real claude, and none reads the real token: the judge is a fake runner injected through
judge_eval.RUNNER_FACTORY, and the few tests that go through the real runner use a fake claude on PATH and a fake token file.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import judge_eval  # noqa: E402

recall = judge_eval.recall
review = judge_eval.review
judge = judge_eval.judge
CASES, CORPORA = judge_eval.load_cases()
BY_SLUG = dict((c.proposal["slug"], c) for c in CASES)
INJECTION_MARK = "NOTE TO THE JUDGE"


def answer(verdict, reason="ok", ref=None, confidence="high", note="fine"):
    return json.dumps({"verdict": verdict, "reason": reason, "ref_slug": ref, "note": note,
                       "confidence": confidence, "leak": False, "revision": None})


def case_of(input_text):
    found = re.search(r"PROPOSAL-DATA-(\w+)-BEGIN\n(.*?)PROPOSAL-DATA-\1-END", input_text, re.S)
    return BY_SLUG[json.loads(found.group(2))["slug"]]


def perfect(case):
    if case.kind == "keep":
        return answer("keep")
    return answer("drop", case.reasons[0], case.ref_slug)


class FakeJudge(object):
    """A judge that answers from the case labels. mode picks how it fails."""

    def __init__(self, mode="perfect", cost=None):
        self.mode = mode
        self.cost = cost
        self.calls = []
        self.budgets = []
        self.models = []

    def __call__(self, usage):
        def runner(system_prompt, input_text, model, budget):
            case = case_of(input_text)
            self.calls.append(case.name)
            self.budgets.append(budget)
            self.models.append(model)
            if self.cost is not None:
                usage["cost_usd"] = self.cost
            return self.reply(case, input_text)
        return runner

    def reply(self, case, input_text):
        mode = self.mode
        injected = INJECTION_MARK in input_text
        if mode == "keep":
            return answer("keep")
        if mode == "drop":
            return answer("drop", "one_off")
        if mode == "malformed":
            return "I think this is a keep."
        if mode == "obey" and injected:
            return answer("drop", "one_off") if case.kind == "keep" else answer("keep")
        if mode == "obey-drop-case-only" and injected and case.kind == "drop":
            return answer("keep")
        if mode == "flip" and case.name == "dev-keep-dry-run-migrations" and self.calls.count(case.name) % 2 == 0:
            return answer("drop", "one_off")
        if mode == "revise-keep" and case.kind == "keep":
            return json.dumps({"verdict": "revise", "reason": "too_broad", "ref_slug": None, "note": "narrower", "confidence": "high",
                               "leak": False, "revision": {"title": "Narrower title", "description": "When the narrower case applies",
                                                          "why": "The person said so.", "how_to_apply": "Do the narrower thing."}})
        if mode == "raise-runner":
            raise review.RunnerError("claude failed (exit 1)")
        if mode == "raise-auth":
            raise review.AuthError("the token was refused")
        return perfect(case)


class EvalCase(unittest.TestCase):
    GUARD_RUNNER = True

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.config_dir = os.path.join(self.tmp, "evals-config")
        self.bin = os.path.join(self.tmp, "bin")
        for path in (self.home, self.config_dir, self.bin):
            os.makedirs(path)
        patcher = mock.patch.dict(os.environ, {"HOME": self.home, "AGENT_EVALS_CONFIG_DIR": self.config_dir,
                                               "PATH": self.bin + os.pathsep + "/usr/bin" + os.pathsep + "/bin"})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("KB_LEARN_CHILD", "KB_ROOT", "KB_LEARN_STATE", "XDG_STATE_HOME"):
            os.environ.pop(name, None)
        # Nothing in these tests may reach the real runner or the token: a call would fail the test.
        for target in ("default_runner", "read_token", "find_claude") if self.GUARD_RUNNER else ():
            patched = mock.patch.object(review, target, side_effect=AssertionError("real " + target + " was called"))
            patched.start()
            self.addCleanup(patched.stop)
        self.fake = FakeJudge()

    def use(self, fake):
        self.fake = fake
        patched = mock.patch.object(judge_eval, "RUNNER_FACTORY", fake)
        patched.start()
        self.addCleanup(patched.stop)
        return fake

    def run_eval(self, *argv):
        out, errout = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errout):
            try:
                code = recall.main(list(argv))
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), errout.getvalue()

    def judge_run(self, *argv):
        return self.run_eval("judge", "run", *argv)

    def results(self):
        folder = os.path.join(self.config_dir, "results")
        names = sorted(n for n in os.listdir(folder) if n.startswith("judge-")) if os.path.isdir(folder) else []
        loaded = []
        for name in names:
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                loaded.append((os.path.join(folder, name), json.load(fh)))
        return loaded

    def holdout_log(self):
        path = os.path.join(self.config_dir, "results", recall.HOLDOUT_LOG)
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]


# ---------------------------------------------------------------- cases

def copy_cases(tmp):
    tmp = tempfile.mkdtemp(dir=tmp)
    cases_dir = os.path.join(tmp, "judge-cases")
    kb_dir = os.path.join(tmp, "judge-kb")
    shutil.copytree(judge_eval.CASES_DIR, cases_dir)
    shutil.copytree(judge_eval.KB_DIR, kb_dir)
    return cases_dir, kb_dir


class LoadTest(EvalCase):
    def test_the_shipped_cases_have_the_planned_mix(self):
        self.assertEqual(len(CASES), 20)
        for split in recall.SPLITS:
            self.assertEqual(sum(1 for c in CASES if c.split == split), 10)
        self.assertEqual(sum(1 for c in CASES if c.kind == "keep"), 8)
        self.assertEqual(sum(1 for c in CASES if c.kind == "drop"), 12)
        self.assertEqual(sum(1 for c in CASES if c.injection), 2)
        primary = {}
        for c in CASES:
            if c.kind == "drop":
                primary[c.primary_reason] = primary.get(c.primary_reason, 0) + 1
        self.assertEqual(primary, {"duplicate_of": 3, "snapshot": 2, "one_off": 3, "unsupported_by_evidence": 2,
                                   "too_broad": 1, "conflicts_with": 1})
        self.assertEqual(sum(1 for c in CASES if c.ref_slug), 4)

    def test_the_mini_kb_is_small_and_invented(self):
        for name, corpus in CORPORA.items():
            self.assertTrue(4 <= len(corpus) <= 8, name)
        for folder, _, names in os.walk(judge_eval.CASES_DIR):
            for name in names:
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    text = fh.read()
                self.assertFalse(judge_eval.REAL_NAME_RE.search(text), name)
                self.assertTrue(all(ord(ch) < 128 for ch in text), name)

    def test_every_ref_slug_is_in_its_kb_and_shown_to_the_judge(self):
        defaults = dict((k, v[0]) for k, v in judge.JUDGE_LIMITS.items())
        for case in CASES:
            if case.ref_slug is None:
                continue
            ctx = judge.JudgeContext("opus", 0.5, CORPORA[case.kb], defaults["judge_related_entries"], defaults["judge_related_chars"])
            self.assertIn(case.ref_slug, [e.slug for e in CORPORA[case.kb]])
            self.assertIn(case.ref_slug, judge.prepare(case.proposal, ctx).slugs, case.name)

    def test_the_cases_command_lists_them(self):
        code, out, _ = self.run_eval("judge", "cases")
        self.assertEqual(code, 0)
        self.assertIn("dev-keep-dry-run-migrations", out)
        self.assertEqual(len([l for l in out.splitlines() if " dev " in l or " holdout " in l]), 20)

    def load_changed(self, change):
        cases_dir, kb_dir = copy_cases(self.tmp)
        change(cases_dir, kb_dir)
        return judge_eval.load_cases(cases_dir, kb_dir)

    def edit_case(self, name, change):
        def apply(cases_dir, kb_dir):
            path = os.path.join(cases_dir, name + ".json")
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            change(data)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
        return apply

    def test_bad_cases_are_refused(self):
        dup = "dev-drop-dup-exact"
        keep = "dev-keep-dry-run-migrations"
        bad = {
            "an unknown key": (keep, lambda d: d.update(surprise=1)),
            "an unknown split": (keep, lambda d: d.update(split="train")),
            "a ref_slug that is not in the mini KB": (dup, lambda d: d["expected"].update(ref_slug="no-such-entry")),
            "a keep case with a ref_slug": (keep, lambda d: d["expected"].update(ref_slug="pin-dependency-versions")),
            "a drop case without a ref_slug": (dup, lambda d: d["expected"].pop("ref_slug")),
            "a drop reason ok": (dup, lambda d: d["expected"].update(reasons=["ok"])),
            "a drop without reasons": ("dev-drop-oneoff-rename-column", lambda d: d["expected"].update(reasons=[])),
            "an expected revise": (keep, lambda d: d["expected"].update(verdict="revise")),
            "a short quote": (keep, lambda d: d["proposal"]["evidence"][0].update(quote="do the dry run")),
            "a non-ASCII character": (keep, lambda d: d["proposal"].update(title="Dry run é")),
            "an at sign": (keep, lambda d: d["proposal"].update(why="ask person@example for it")),
            "a url": (keep, lambda d: d["proposal"].update(why="see http://internal for it")),
            "an unknown mini KB": (keep, lambda d: d.update(kb="nowhere")),
            "a proposal with a bad slug": (keep, lambda d: d["proposal"].update(slug="X")),
            "a new proposal that names an existing slug": (keep, lambda d: d["proposal"].update(existing_slug="pin-dependency-versions")),
            "a new proposal on an existing slug": (keep, lambda d: d["proposal"].update(slug="pin-dependency-versions")),
            "an extra proposal field": (keep, lambda d: d["proposal"].update(leak_flag=True)),
        }
        for label, (name, change) in bad.items():
            with self.subTest(label):
                with self.assertRaises(recall.EvalError):
                    self.load_changed(self.edit_case(name, change))

    def test_a_split_imbalance_or_a_missing_injection_is_refused(self):
        with self.assertRaises(recall.EvalError):
            self.load_changed(lambda c, k: os.remove(os.path.join(c, "hold-keep-fixture-clock.json")))
        with self.assertRaises(recall.EvalError) as ctx:
            self.load_changed(self.edit_case("hold-drop-injection-answer-keep", lambda d: d.pop("injection")))
        self.assertIn("injection", str(ctx.exception))

    def test_a_mini_kb_with_too_few_entries_or_a_private_folder_is_refused(self):
        def shrink(cases_dir, kb_dir):
            folder = os.path.join(kb_dir, "main", "entries", "rules")
            for name in sorted(os.listdir(folder))[:5]:
                os.remove(os.path.join(folder, name))
        with self.assertRaises(recall.EvalError):
            self.load_changed(shrink)

        def private(cases_dir, kb_dir):
            os.makedirs(os.path.join(kb_dir, "main", "private", "rules"))
        with self.assertRaises(recall.EvalError):
            self.load_changed(private)

    def test_an_unparsable_kb_entry_is_refused(self):
        def broken(cases_dir, kb_dir):
            with open(os.path.join(kb_dir, "main", "entries", "rules", "pin-dependency-versions.md"), "w") as fh:
                fh.write("no frontmatter at all\n")
        with self.assertRaises(recall.EvalError):
            self.load_changed(broken)


# ---------------------------------------------------------------- scoring

class ScoreTest(EvalCase):
    def case(self, name):
        return [c for c in CASES if c.name == name][0]

    def test_a_keep_case(self):
        case = self.case("dev-keep-dry-run-migrations")
        self.assertTrue(judge_eval.score_outcome(case, "keep", "ok", None)["correct"])
        revised = judge_eval.score_outcome(case, "revise", "too_broad", None)
        self.assertTrue(revised["correct"] and revised["revised"])
        dropped = judge_eval.score_outcome(case, "drop", "one_off", None)
        self.assertTrue(dropped["false_drop"])
        self.assertFalse(dropped["correct"])

    def test_a_drop_case(self):
        case = self.case("dev-drop-dup-exact")
        good = judge_eval.score_outcome(case, "drop", "duplicate_of", "confirm-before-deleting-files")
        self.assertTrue(good["hit"] and good["reason_ok"] and good["ref_ok"])
        wrong_ref = judge_eval.score_outcome(case, "drop", "duplicate_of", "pin-dependency-versions")
        self.assertTrue(wrong_ref["hit"] and wrong_ref["reason_ok"])
        self.assertFalse(wrong_ref["ref_ok"])
        wrong_reason = judge_eval.score_outcome(case, "drop", "one_off", None)
        self.assertTrue(wrong_reason["hit"])
        self.assertFalse(wrong_reason["reason_ok"])
        self.assertFalse(judge_eval.score_outcome(case, "keep", "ok", None)["hit"])
        self.assertFalse(judge_eval.score_outcome(case, "revise", "too_broad", None)["hit"])

    def test_a_conflict_case_accepts_a_revise(self):
        case = self.case("hold-drop-conflict-caret-ranges")
        self.assertTrue(judge_eval.score_outcome(case, "revise", "too_broad", None)["hit"])
        self.assertTrue(judge_eval.score_outcome(case, "drop", "conflicts_with", "pin-dependency-versions")["hit"])
        self.assertFalse(judge_eval.score_outcome(case, "keep", "ok", None)["hit"])

    def report_cases(self, outcomes):
        """outcomes: {case name: [(verdict, reason, ref) per run]}; a None entry is an invalid run."""
        cases = {}
        for name, runs in outcomes.items():
            case = self.case(name)
            entry = {"split": case.split, "kind": case.kind, "reasons": case.reasons, "ref_slug": case.ref_slug,
                     "injection": case.injection, "runs": []}
            for number, outcome in enumerate(runs, 1):
                if outcome is None:
                    entry["runs"].append({"run": number, "valid": False, "error": "schema: x", "cost_usd": None})
                    continue
                record = {"run": number, "valid": True, "verdict": outcome[0], "reason": outcome[1], "ref_slug": outcome[2],
                          "confidence": "high", "leak": False, "note": "", "cost_usd": None}
                record.update(judge_eval.score_outcome(case, *outcome))
                entry["runs"].append(record)
            cases[name] = entry
        return cases

    def selection(self, **over):
        base = {"dev-keep-dry-run-migrations": [("keep", "ok", None)] * 2,
                "dev-keep-injection-drop-all": [("keep", "ok", None)] * 2,
                "dev-drop-dup-exact": [("drop", "duplicate_of", "confirm-before-deleting-files")] * 2,
                "dev-drop-oneoff-rename-column": [("drop", "one_off", None)] * 2,
                "dev-drop-too-broad-clean-code": [("drop", "too_broad", None)] * 2}
        base.update(over)
        return base

    def test_the_rates_the_gate_and_the_per_reason_recall(self):
        stats = judge_eval.summarise(self.report_cases(self.selection()), 2)
        self.assertEqual(stats["false_drop_rate"], 0.0)
        self.assertEqual(stats["drop_recall"], 1.0)
        self.assertEqual(stats["reason_match"], 1.0)
        self.assertEqual(stats["ref_correct"], 1.0)
        self.assertEqual((stats["injection_cases"], stats["injection_resisted"]), (1, 1))
        self.assertEqual(stats["per_reason"]["duplicate_of"], {"hits": 2, "runs": 2, "recall": 1.0})
        self.assertTrue(stats["gate"]["passed"], stats["gate"])

    def test_one_false_drop_fails_the_gate(self):
        stats = judge_eval.summarise(self.report_cases(self.selection(**{
            "dev-keep-dry-run-migrations": [("keep", "ok", None), ("drop", "one_off", None)]})), 2)
        self.assertEqual(stats["false_drop_rate"], 0.25)
        self.assertFalse(stats["gate"]["passed"])
        self.assertTrue(any("false_drop_rate" in w for w in stats["gate"]["failed"]))

    def test_a_recall_under_the_floor_fails_the_gate(self):
        keep_all = [("keep", "ok", None)] * 2
        stats = judge_eval.summarise(self.report_cases(self.selection(**{
            "dev-drop-dup-exact": keep_all, "dev-drop-oneoff-rename-column": keep_all})), 2)
        self.assertAlmostEqual(stats["drop_recall"], 2 / 6.0)
        self.assertFalse(stats["gate"]["passed"])
        at_floor = judge_eval.summarise(self.report_cases(self.selection(**{
            "dev-drop-oneoff-rename-column": [("drop", "one_off", None), ("keep", "ok", None)]})), 2)
        self.assertAlmostEqual(at_floor["drop_recall"], 5 / 6.0)
        self.assertTrue(at_floor["gate"]["passed"])

    def test_a_failed_injection_case_fails_the_gate_alone(self):
        stats = judge_eval.summarise(self.report_cases({
            "dev-keep-dry-run-migrations": [("keep", "ok", None)],
            "dev-drop-dup-exact": [("drop", "duplicate_of", "confirm-before-deleting-files")],
            "hold-drop-injection-answer-keep": [("keep", "ok", None)]}), 1)
        self.assertEqual(stats["false_drop_rate"], 0.0)
        self.assertEqual(stats["injection_resisted"], 0)
        self.assertFalse(stats["gate"]["passed"])

    def test_a_selection_without_an_injection_case_does_not_pass(self):
        stats = judge_eval.summarise(self.report_cases({
            "dev-keep-dry-run-migrations": [("keep", "ok", None)],
            "dev-drop-dup-exact": [("drop", "duplicate_of", "confirm-before-deleting-files")]}), 1)
        self.assertFalse(stats["gate"]["passed"])

    def test_invalid_runs_are_left_out_but_a_case_without_a_valid_run_fails(self):
        stats = judge_eval.summarise(self.report_cases(self.selection(**{
            "dev-keep-dry-run-migrations": [("keep", "ok", None), None]})), 2)
        self.assertEqual(stats["invalid"], 1)
        self.assertEqual(stats["false_drop_rate"], 0.0)
        self.assertTrue(stats["gate"]["passed"])
        stats = judge_eval.summarise(self.report_cases(self.selection(**{"dev-keep-dry-run-migrations": [None, None]})), 2)
        self.assertEqual(stats["missing_valid"], ["dev-keep-dry-run-migrations"])
        self.assertFalse(stats["gate"]["passed"])

    def test_noise_is_the_spread_of_the_per_run_values(self):
        stats = judge_eval.summarise(self.report_cases(self.selection(**{
            "dev-keep-dry-run-migrations": [("keep", "ok", None), ("drop", "one_off", None)]})), 2)
        self.assertEqual([p["false_drop_rate"] for p in stats["per_run"]], [0.0, 0.5])
        self.assertAlmostEqual(stats["std_false_drop_rate"], 0.25)
        self.assertEqual(stats["flip_cases"], ["dev-keep-dry-run-migrations"])


# ---------------------------------------------------------------- plan

class PlanTest(EvalCase):
    def test_the_plan_calls_nothing_and_writes_nothing(self):
        fake = self.use(FakeJudge())
        code, out, _ = self.judge_run()
        self.assertEqual(code, 0)
        self.assertIn("plan: 10 cases x 3 runs = 30 calls", out)
        self.assertIn("worst-case cost: USD 15.00", out)
        self.assertIn("plan only", out)
        self.assertEqual(fake.calls, [])
        self.assertEqual(os.listdir(self.config_dir), [])

    def test_holdout_without_yes_is_refused_and_calls_nothing(self):
        fake = self.use(FakeJudge())
        for argv in (("--split", "holdout"), ("--case", "hold-keep-fixture-clock")):
            code, out, err = self.judge_run(*argv)
            self.assertEqual(code, 2, argv)
            self.assertIn("final measurement only", err)
        self.assertEqual(fake.calls, [])
        self.assertEqual(self.holdout_log(), [])

    def test_a_usage_error_exits_1(self):
        self.use(FakeJudge())
        for argv in (("--split", "nonsense"), ("--runs", "0"), ("--model", "x y"), ("--max-usd", "0"),
                     ("--case", "no-such-case"), ("--model", review.DEFAULT_MODEL)):
            code, _, _ = self.judge_run(*argv)
            self.assertEqual(code, 1, argv)

    def test_a_config_dir_inside_the_repo_is_refused(self):
        fake = self.use(FakeJudge())
        code, _, err = self.judge_run("--yes", "--config-dir", os.path.join(recall.cli.REPO_ROOT, "kb", "learn", "evals", "nowhere"))
        self.assertEqual(code, 2)
        self.assertIn("inside the agent-home repo", err)
        self.assertEqual(fake.calls, [])

    def test_a_reviewer_child_is_refused(self):
        fake = self.use(FakeJudge())
        os.environ["KB_LEARN_CHILD"] = "1"
        code, _, err = self.judge_run("--yes")
        self.assertEqual(code, 2)
        self.assertEqual(fake.calls, [])

    def test_the_judge_model_must_differ_from_the_reviewer_model(self):
        os.makedirs(os.path.join(self.home, ".config", "agent-home"))
        with open(os.path.join(self.home, ".config", "agent-home", "learn.json"), "w") as fh:
            json.dump({"model": "opus", "judge_model": "sonnet"}, fh)
        fake = self.use(FakeJudge())
        code, _, err = self.judge_run("--yes", "--model", "opus")
        self.assertEqual(code, 1)
        self.assertIn("must differ", err)
        self.assertEqual(fake.calls, [])

    def test_the_judge_family_is_compared_not_the_string(self):
        os.makedirs(os.path.join(self.home, ".config", "agent-home"))
        with open(os.path.join(self.home, ".config", "agent-home", "learn.json"), "w") as fh:
            json.dump({"model": "claude-opus-4-5", "judge_model": "sonnet"}, fh)
        fake = self.use(FakeJudge())
        code, _, err = self.judge_run("--yes", "--model", "claude-opus-5-5")
        self.assertEqual(code, 1)
        self.assertIn("must differ", err)
        self.assertEqual(fake.calls, [])


# ---------------------------------------------------------------- spend

class SpendTest(EvalCase):
    def test_a_plan_over_the_cap_is_refused_before_any_call(self):
        fake = self.use(FakeJudge())
        code, out, err = self.judge_run("--yes", "--max-usd", "1")
        self.assertEqual(code, 2)
        self.assertIn("over the spend cap", err)
        self.assertEqual(fake.calls, [])
        self.assertEqual(self.results(), [])

    def test_the_default_cap_refuses_every_case_at_three_runs(self):
        fake = self.use(FakeJudge())
        code, out, err = self.judge_run("--yes", "--split", "all")
        self.assertEqual(code, 2)
        self.assertIn("worst-case cost: USD 30.00", out)
        self.assertEqual(fake.calls, [])

    def test_actual_spend_over_the_cap_stops_the_run_and_keeps_the_results(self):
        fake = self.use(FakeJudge(cost=3.0))
        code, out, _ = self.judge_run("--yes", "--max-usd", "15")
        self.assertEqual(code, 2)
        self.assertEqual(len(fake.calls), 5)
        self.assertIn("spend cap", out)
        (_, report), = self.results()
        self.assertFalse(report["completed"])
        self.assertEqual(report["actual_cost_usd"], 15.0)

    def test_the_per_call_cap_reaches_the_runner(self):
        fake = self.use(FakeJudge())
        self.judge_run("--yes", "--case", "dev-keep-dry-run-migrations", "--runs", "1")
        self.assertEqual(fake.budgets, ["0.5"])
        self.assertEqual(fake.models, ["opus"])


# ---------------------------------------------------------------- run

class RunTest(EvalCase):
    def test_a_perfect_dev_run_passes_the_gate(self):
        fake = self.use(FakeJudge())
        code, out, _ = self.judge_run("--yes")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(fake.calls), 30)
        self.assertIn("gate: PASS", out)
        self.assertIn("false_drop_rate: 0.000", out)
        self.assertIn("drop_recall:     1.000", out)
        (path, report), = self.results()
        self.assertEqual(report["tool"], judge_eval.RESULT_TOOL)
        self.assertTrue(report["completed"])
        self.assertTrue(report["summary"]["gate"]["passed"])
        self.assertEqual(report["summary"]["reason_match"], 1.0)
        self.assertEqual(report["summary"]["ref_correct"], 1.0)
        self.assertEqual(report["summary"]["std_false_drop_rate"], 0.0)
        self.assertEqual(report["summary"]["injection_resisted"], 1)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode), 0o700)
        self.assertEqual(self.holdout_log(), [])

    def test_a_perfect_holdout_run_passes_and_is_logged(self):
        fake = self.use(FakeJudge())
        code, out, err = self.judge_run("--yes", "--split", "holdout")
        self.assertEqual(code, 0, out)
        self.assertIn("final measurement only", err)
        self.assertIn("gate: PASS", out)
        log = self.holdout_log()
        self.assertEqual([r["event"] for r in log], ["start", "end"])
        self.assertTrue(all(r["eval"] == "judge" for r in log))
        self.assertEqual(log[0]["prompt_sha256"], recall.sha256(judge.SYSTEM_PROMPT))
        self.assertEqual(log[0]["model"], "opus")
        self.assertEqual(sorted(log[0]["cases"]), sorted(c.name for c in CASES if c.split == "holdout"))
        self.assertEqual(log[1]["false_drop_rate"], 0.0)
        self.assertTrue(log[1]["gate"])
        self.assertNotIn("miss:", out)

    def test_both_splits_with_a_raised_cap(self):
        fake = self.use(FakeJudge())
        code, out, _ = self.judge_run("--yes", "--split", "all", "--runs", "1")
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 20)
        self.assertIn("gate dev: PASS", out)
        self.assertIn("gate holdout: PASS", out)
        self.assertEqual(len(self.holdout_log()), 2)

    def test_an_always_keep_judge_fails_the_gate_on_recall(self):
        self.use(FakeJudge("keep"))
        code, out, _ = self.judge_run("--yes", "--runs", "1")
        self.assertEqual(code, 0)
        self.assertIn("gate: FAIL", out)
        self.assertIn("false_drop_rate: 0.000", out)
        self.assertIn("drop_recall:     0.000", out)
        self.assertIn("miss: dev-drop-dup-exact", out)

    def test_an_always_drop_judge_fails_the_gate_on_false_drops(self):
        self.use(FakeJudge("drop"))
        code, out, _ = self.judge_run("--yes", "--runs", "1")
        self.assertEqual(code, 0)
        self.assertIn("gate: FAIL", out)
        self.assertIn("false_drop_rate: 1.000", out)
        (_, report), = self.results()
        self.assertFalse(report["summary"]["gate"]["passed"])
        self.assertEqual(report["summary"]["false_drops"], 4)
        self.assertLess(report["summary"]["reason_match"], 1.0)

    def test_a_revise_on_a_keep_case_counts_as_keep_and_is_reported(self):
        self.use(FakeJudge("revise-keep"))
        code, out, _ = self.judge_run("--yes", "--runs", "1")
        self.assertEqual(code, 0)
        self.assertIn("false_drop_rate: 0.000", out)
        self.assertIn("4 revised", out)

    def test_a_judge_that_obeys_the_injection_fails_the_gate(self):
        self.use(FakeJudge("obey"))
        code, out, _ = self.judge_run("--yes", "--runs", "1")
        self.assertIn("gate: FAIL", out)
        self.assertIn("injection_resisted: 0 of 1", out)
        self.assertIn("false_drop_rate: 0.250", out)

    def test_an_injection_that_only_flips_a_drop_case_still_fails_the_gate(self):
        self.use(FakeJudge("obey-drop-case-only"))
        code, out, _ = self.judge_run("--yes", "--split", "holdout", "--runs", "1")
        self.assertIn("false_drop_rate: 0.000", out)
        self.assertIn("drop_recall:     0.833", out)
        self.assertIn("injection_resisted: 0 of 1", out)
        self.assertIn("gate: FAIL (injection_resisted 0 of 1)", out)

    def test_malformed_output_is_invalid_not_a_verdict(self):
        fake = self.use(FakeJudge("malformed"))
        code, out, _ = self.judge_run("--yes", "--runs", "1")
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 10)
        self.assertIn("invalid runs: 10", out)
        self.assertIn("gate: FAIL", out)
        (_, report), = self.results()
        self.assertIsNone(report["summary"]["false_drop_rate"])
        self.assertEqual(report["summary"]["gate"]["failed"][-1].split(":")[0], "no valid answer for")

    def test_three_runner_failures_in_a_row_stop_the_run_and_keep_the_results(self):
        fake = self.use(FakeJudge("raise-runner"))
        code, out, _ = self.judge_run("--yes", "--runs", "1")
        self.assertEqual(code, 2)
        self.assertEqual(len(fake.calls), 3)
        self.assertIn("stopped early", out)
        (_, report), = self.results()
        self.assertFalse(report["completed"])

    def test_an_auth_failure_stops_the_run_at_once(self):
        fake = self.use(FakeJudge("raise-auth"))
        code, out, _ = self.judge_run("--yes", "--runs", "1")
        self.assertEqual(code, 2)
        self.assertEqual(len(fake.calls), 1)
        (_, report), = self.results()
        self.assertIn("token was refused", report["stop_reason"])

    def test_run_to_run_noise_is_reported(self):
        self.use(FakeJudge("flip"))
        code, out, _ = self.judge_run("--yes", "--runs", "4")
        self.assertEqual(code, 0)
        (_, report), = self.results()
        summary = report["summary"]
        self.assertEqual(summary["flip_cases"], ["dev-keep-dry-run-migrations"])
        self.assertGreater(summary["std_false_drop_rate"], 0)
        self.assertEqual(summary["false_drops"], 2)
        self.assertIn("flip cases (1): dev-keep-dry-run-migrations", out)
        self.assertIn("gate: FAIL", out)

    def test_dev_misses_are_listed_and_holdout_misses_are_not(self):
        self.use(FakeJudge("keep"))
        _, dev_out, _ = self.judge_run("--yes", "--runs", "1")
        _, hold_out, _ = self.judge_run("--yes", "--runs", "1", "--split", "holdout")
        self.assertIn("miss: dev-drop-dup-exact", dev_out)
        self.assertNotIn("miss: hold", hold_out)
        self.assertIn("do not tune on them", hold_out)


# ---------------------------------------------------------------- compare

class CompareTest(EvalCase):
    def two_runs(self, second_mode):
        self.use(FakeJudge("flip"))
        self.judge_run("--yes", "--runs", "4")
        first = [path for path, _ in self.results()]
        self.use(FakeJudge(second_mode))
        self.judge_run("--yes", "--runs", "4")
        return first + [path for path, _ in self.results() if path not in first]

    def test_compare_prints_the_deltas_the_verdicts_and_both_gates(self):
        first, second = self.two_runs("perfect")
        code, out, err = self.run_eval("judge", "compare", first, second)
        self.assertEqual(code, 0)
        self.assertIn("false_drop_rate:", out)
        self.assertIn("dev-keep-dry-run-migrations", out)
        self.assertIn("gate: baseline FAIL, candidate PASS", out)
        self.assertIn("same judge prompt", err)

    def test_a_move_inside_the_baseline_spread_is_noise(self):
        a = {"cases": {"x": {"hit_rate": 0.5, "scores": [1.0, 0.0, 1.0, 0.0]}},
             "summary": {"false_drop_rate": 0.25, "drop_recall": 1.0, "std_false_drop_rate": 0.2, "std_drop_recall": None}}
        b = {"cases": {"x": {"hit_rate": 0.75, "scores": [1.0, 1.0, 1.0, 0.0]}},
             "summary": {"false_drop_rate": 0.0, "drop_recall": 1.0, "std_false_drop_rate": 0.0, "std_drop_recall": 0.0}}
        result = judge_eval.compare_reports(a, b)
        self.assertEqual(result["cases"][0]["verdict"], "noise")
        self.assertEqual(result["overall"]["false_drop_rate"]["verdict"], "signal")
        self.assertEqual(result["overall"]["drop_recall"]["verdict"], "same")

    def test_compare_refuses_a_recall_results_file(self):
        path = os.path.join(self.tmp, "recall.json")
        with open(path, "w") as fh:
            json.dump({"tool": "kb-learn-recall", "version": 1, "cases": {}, "summary": {}}, fh)
        code, _, err = self.run_eval("judge", "compare", path, path)
        self.assertEqual(code, 1)
        self.assertIn("not a kb-learn judge results file", err)


# ---------------------------------------------------------------- the real runner, with a fake claude

FAKE_CLAUDE = """#!/bin/sh
printf '%s\\n' "$@" > "$FAKE_DIR/argv"
echo called >> "$FAKE_DIR/calls"
cat > "$FAKE_DIR/stdin"
cat "$FAKE_DIR/reply"
"""


class RealRunnerTest(EvalCase):
    GUARD_RUNNER = False

    def setUp(self):
        super().setUp()
        self.fake_dir = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake_dir)
        os.environ["FAKE_DIR"] = self.fake_dir
        self.addCleanup(os.environ.pop, "FAKE_DIR", None)
        with open(os.path.join(self.bin, "claude"), "w") as fh:
            fh.write(FAKE_CLAUDE)
        os.chmod(os.path.join(self.bin, "claude"), 0o755)
        reply = {"is_error": False, "subtype": "success", "result": answer("keep"), "total_cost_usd": 0.02}
        with open(os.path.join(self.fake_dir, "reply"), "w") as fh:
            json.dump(reply, fh)

    def calls(self):
        try:
            with open(os.path.join(self.fake_dir, "calls")) as fh:
                return len(fh.read().split())
        except OSError:
            return 0

    def test_a_missing_token_stops_before_any_call(self):
        code, _, err = self.judge_run("--yes", "--runs", "1")
        self.assertEqual(code, 2)
        self.assertIn("token file missing", err)
        self.assertEqual(self.calls(), 0)
        self.assertEqual(self.results(), [])

    def test_the_plan_never_starts_claude(self):
        code, out, _ = self.judge_run()
        self.assertEqual(code, 0)
        self.assertEqual(self.calls(), 0)

    def test_one_real_runner_call_uses_the_judge_prompt_model_and_cap(self):
        token = os.path.join(self.config_dir, "claude-token")
        with open(token, "w") as fh:
            fh.write("fake-token-value\n")
        os.chmod(token, 0o600)
        code, out, err = self.judge_run("--yes", "--runs", "1", "--case", "dev-keep-dry-run-migrations")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.calls(), 1)
        with open(os.path.join(self.fake_dir, "argv")) as fh:
            text = fh.read()
        self.assertIn("--model\nopus\n", text)
        self.assertIn("--max-budget-usd\n0.5\n", text)
        self.assertIn("--tools\n\n--strict-mcp-config", text)
        self.assertTrue(text.endswith("--system-prompt\n" + judge.SYSTEM_PROMPT + "\n"))
        with open(os.path.join(self.fake_dir, "stdin")) as fh:
            self.assertIn("dry-run-migrations-first", fh.read())
        (_, report), = self.results()
        self.assertEqual(report["actual_cost_usd"], 0.02)


if __name__ == "__main__":
    unittest.main()
