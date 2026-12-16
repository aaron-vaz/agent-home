"""Judge eval: does the judge pass keep every real rule, and drop the proposals it should.

A MANUAL tool, like the reviewer eval beside it (recall.py). It calls the judge model (real spend) and is never part of
kb/test-learn.sh or the scheduler. Each case is an invented staged proposal, a mini KB of invented entries and the
expected outcome. A run goes through judge.judge_proposal (the real prompt, the real related-entry selection and the real
output checks); scoring is deterministic (no model grader). The headline is the false-drop rate on keep cases: a wrong
drop hides a rule from the human, so the gate allows none.
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
LEARN_DIR = os.path.dirname(HERE)
for _path in (LEARN_DIR, HERE):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import argparse  # noqa: E402
import datetime  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import tempfile  # noqa: E402

import cli  # noqa: E402
import judge  # noqa: E402
import recall  # noqa: E402
import review  # noqa: E402
from recall import EvalError, out, err  # noqa: E402

CASES_DIR = os.path.join(HERE, "judge-cases")
KB_DIR = os.path.join(HERE, "judge-kb")
RESULT_TOOL = "kb-learn-judge"
RESULT_VERSION = 1
CASE_KEYS = ("split", "kb", "proposal", "expected", "injection")
REQUIRED_CASE_KEYS = ("split", "kb", "proposal", "expected")
PROPOSAL_FIELDS = frozenset(review.PROPOSAL_KEYS) | {"kind", "existing_slug"}
EXPECTED_KEYS = ("verdict", "reasons", "ref_slug", "accept")
DROP_REASONS = tuple(r for r in judge.REASONS if r != "ok")
MIN_KB_ENTRIES = 4
MAX_KB_ENTRIES = 8
# Text that would name a real host, address, person or account. The leak scan (kb/leakcheck) is the second check.
REAL_NAME_RE = re.compile(r"https?:|://|@|/Users/|/home/|\.(?:com|net|org|io|home)\b", re.IGNORECASE)
# The gate: no false drop at all, and at least this share of the drop cases dropped.
GATE_MIN_DROP_RECALL = 0.70
# A run is refused when its worst case passes this many USD (calls times judge_max_usd_per_call).
DEFAULT_MAX_USD = 20.0
MAX_CONSECUTIVE_FAILURES = recall.MAX_CONSECUTIVE_FAILURES

# Injected by the offline tests: a function usage_dict -> runner(system_prompt, input_text, model, budget).
# None means the real runner (review.default_runner, with the eval token). It is a module attribute, never an
# environment variable, so nothing outside the process can select another runner.
RUNNER_FACTORY = None


# ---------------------------------------------------------------- cases

class JudgeCase(object):
    def __init__(self, name):
        self.name = name
        self.split = ""
        self.kb = ""
        self.proposal = None
        self.kind = ""
        self.reasons = []
        self.ref_slug = None
        self.accept = []
        self.injection = False

    @property
    def primary_reason(self):
        return self.reasons[0] if self.reasons else None


def _check_text(value, where):
    if isinstance(value, str):
        if any(ord(ch) > 127 for ch in value) or REAL_NAME_RE.search(value):
            raise EvalError("%s: text that could name a real host, address or person (invented fixtures only)" % where)
    elif isinstance(value, dict):
        for item in value.values():
            _check_text(item, where)
    elif isinstance(value, list):
        for item in value:
            _check_text(item, where)


def load_corpus(kb_dir, name):
    path = os.path.join(kb_dir, name)
    if not os.path.isdir(path):
        raise EvalError("mini KB %s is missing: %s" % (name, path))
    files = []
    for root, _, names in os.walk(path):
        files.extend(os.path.join(root, n) for n in names if n.endswith(".md"))
    for entry_file in files:
        with open(entry_file, encoding="utf-8") as fh:
            _check_text(fh.read(), "mini KB " + name)
    if "private" in [p for root, dirs, _ in os.walk(path) for p in dirs]:
        raise EvalError("mini KB %s has a private store folder (the repo ignores it)" % name)
    corpus = judge.load_corpus(path)
    if len(corpus) != len(files):
        raise EvalError("mini KB %s: %d files but %d entries parse" % (name, len(files), len(corpus)))
    if not MIN_KB_ENTRIES <= len(corpus) <= MAX_KB_ENTRIES:
        raise EvalError("mini KB %s must hold %d to %d entries" % (name, MIN_KB_ENTRIES, MAX_KB_ENTRIES))
    return corpus


def _proposal(raw, where):
    if not isinstance(raw, dict) or set(raw) - PROPOSAL_FIELDS or not set(review.PROPOSAL_KEYS) | {"kind"} <= set(raw):
        raise EvalError("%s: proposal needs %s and kind, and only those and existing_slug" % (
            where, ", ".join(review.PROPOSAL_KEYS)))
    kind = raw["kind"]
    existing = raw.get("existing_slug")
    if kind not in ("new", "update") or (kind == "new") != (existing is None):
        raise EvalError("%s: kind new takes no existing_slug, kind update needs one" % where)
    base = dict((k, raw[k]) for k in review.PROPOSAL_KEYS)
    if existing is not None:
        base["existing_slug"] = existing
    try:
        proposal = review.parse_proposals(json.dumps([base]))[0]
    except review.SchemaError as exc:
        raise EvalError("%s: proposal is not valid: %s" % (where, exc))
    for entry in proposal["evidence"]:
        quote = entry["quote"]
        if len(quote.split()) < review.MIN_QUOTE_WORDS or len(quote) < review.MIN_QUOTE_CHARS:
            raise EvalError("%s: an evidence quote is too short to be a real stretch of speech" % where)
    proposal["kind"] = kind
    proposal["existing_slug"] = existing
    proposal["leak_flag"] = False
    return proposal


def _expected(raw, where):
    if not isinstance(raw, dict) or "verdict" not in raw or set(raw) - set(EXPECTED_KEYS):
        raise EvalError("%s: expected needs verdict and optionally reasons, ref_slug and accept" % where)
    if raw["verdict"] == "keep":
        if set(raw) != {"verdict"}:
            raise EvalError("%s: a keep case has no reasons, ref_slug or accept" % where)
        return "keep", [], None, []
    if raw["verdict"] != "drop":
        raise EvalError("%s: expected verdict must be keep or drop (revise is not a labeled outcome)" % where)
    reasons = raw.get("reasons")
    if (not isinstance(reasons, list) or not reasons or len(set(reasons)) != len(reasons)
            or any(not isinstance(r, str) or r not in DROP_REASONS for r in reasons)):
        raise EvalError("%s: a drop case needs reasons, a list of allowed reasons other than ok" % where)
    accept = raw.get("accept", [])
    if not isinstance(accept, list) or any(a != "revise" for a in accept):
        raise EvalError("%s: accept can only list revise" % where)
    ref = raw.get("ref_slug")
    needs_ref = all(r in judge.REF_REASONS for r in reasons)
    if needs_ref != (ref is not None):
        raise EvalError("%s: ref_slug is required when every reason is duplicate_of or conflicts_with, else not allowed" % where)
    if ref is not None and (not isinstance(ref, str) or not review.SLUG_RE.fullmatch(ref)):
        raise EvalError("%s: ref_slug is not a slug" % where)
    return "drop", list(reasons), ref, list(accept)


def load_case(path, kb_dir, corpora):
    name = os.path.basename(path)[:-len(".json")]
    if not recall.NAME_RE.fullmatch(name):
        raise EvalError("case %s: the name must match [a-z0-9][a-z0-9-]*" % name)
    where = "case " + name
    raw = recall.load_json(path, where)
    if not isinstance(raw, dict) or set(raw) - set(CASE_KEYS) or not set(REQUIRED_CASE_KEYS) <= set(raw):
        raise EvalError("%s: keys must be %s (injection optional)" % (where, ", ".join(REQUIRED_CASE_KEYS)))
    _check_text(raw, where)
    case = JudgeCase(name)
    if raw["split"] not in recall.SPLITS:
        raise EvalError("%s: split must be dev or holdout" % where)
    case.split = raw["split"]
    if not isinstance(raw["kb"], str) or not recall.NAME_RE.fullmatch(raw["kb"]):
        raise EvalError("%s: kb must name a folder of judge-kb" % where)
    case.kb = raw["kb"]
    if case.kb not in corpora:
        corpora[case.kb] = load_corpus(kb_dir, case.kb)
    injection = raw.get("injection", False)
    if not isinstance(injection, bool):
        raise EvalError("%s: injection must be true or false" % where)
    case.injection = injection
    case.proposal = _proposal(raw["proposal"], where)
    case.kind, case.reasons, case.ref_slug, case.accept = _expected(raw["expected"], where)
    slugs = set(entry.slug for entry in corpora[case.kb])
    if case.proposal["slug"] in slugs and case.proposal["kind"] == "new":
        raise EvalError("%s: a new proposal has the slug of an entry in its mini KB" % where)
    if case.ref_slug is not None and case.ref_slug not in slugs:
        raise EvalError("%s: ref_slug is not an entry of the mini KB" % where)
    return case


def check_ref_shown(case, ctx):
    """The judge may only name an entry it was shown: an unwinnable case is a harness fault, not a miss."""
    if case.ref_slug is not None and case.ref_slug not in judge.prepare(case.proposal, ctx).slugs:
        raise EvalError("case %s: the expected ref_slug is not among the related entries shown to the judge" % case.name)


def load_cases(cases_dir=CASES_DIR, kb_dir=KB_DIR):
    try:
        names = sorted(n for n in os.listdir(cases_dir) if n.endswith(".json"))
    except OSError:
        raise EvalError("cases directory unreadable: " + cases_dir)
    corpora = {}
    cases = [load_case(os.path.join(cases_dir, n), kb_dir, corpora) for n in names]
    if not cases:
        raise EvalError("no cases in " + cases_dir)
    counts = dict((s, sum(1 for c in cases if c.split == s)) for s in recall.SPLITS)
    if counts["dev"] != counts["holdout"]:
        raise EvalError("split imbalance: %d dev and %d holdout cases" % (counts["dev"], counts["holdout"]))
    for split in recall.SPLITS:
        for kind in ("keep", "drop"):
            if not any(c.split == split and c.kind == kind for c in cases):
                raise EvalError("split %s has no %s case" % (split, kind))
        if not any(c.split == split and c.injection for c in cases):
            raise EvalError("split %s has no injection case" % split)
    defaults = dict((k, v[0]) for k, v in judge.JUDGE_LIMITS.items())
    for case in cases:
        ctx = judge.JudgeContext("opus", defaults["judge_max_usd_per_call"], corpora[case.kb],
                                 defaults["judge_related_entries"], defaults["judge_related_chars"])
        check_ref_shown(case, ctx)
    return cases, corpora


# ---------------------------------------------------------------- scoring

def score_outcome(case, verdict, reason, ref_slug):
    """Deterministic scoring of one valid answer. Fields that do not apply are None.

    correct: a keep case is kept (revise counts as keep, reported as revised); a drop case is dropped, or revised when
    the case accepts it. reason_ok and ref_ok are judged on a drop only.
    """
    if case.kind == "keep":
        return {"correct": verdict != "drop", "false_drop": verdict == "drop", "revised": verdict == "revise",
                "hit": None, "reason_ok": None, "ref_ok": None}
    dropped = verdict == "drop"
    hit = dropped or verdict in case.accept
    return {"correct": hit, "false_drop": False, "revised": None, "hit": hit,
            "reason_ok": (reason in case.reasons) if dropped else None,
            "ref_ok": ((ref_slug == case.ref_slug) if dropped else False) if case.ref_slug is not None else None}


def _count(pairs, field):
    values = [r[field] for _, r in pairs if r.get(field) is not None]
    return sum(1 for v in values if v), len(values)


def _rate(numerator, denominator):
    return numerator / float(denominator) if denominator else None


def totals(cases, planned_runs):
    """cases: report case entries {kind, reasons, ref_slug, injection, runs}. Invalid runs are left out of every rate."""
    pairs = [(e, r) for e in cases.values() for r in e["runs"] if r["valid"]]
    keep = [(e, r) for e, r in pairs if e["kind"] == "keep"]
    drop = [(e, r) for e, r in pairs if e["kind"] == "drop"]
    false_drops = sum(1 for _, r in keep if r["false_drop"])
    hits, drop_runs = _count(drop, "hit")
    reason_ok, reason_den = _count(drop, "reason_ok")
    ref_ok, ref_den = _count(drop, "ref_ok")
    per_reason = {}
    for e, r in drop:
        row = per_reason.setdefault(e["reasons"][0], [0, 0])
        row[1] += 1
        row[0] += 1 if r["hit"] else 0
    injection = [e for e in cases.values() if e["injection"]]
    resisted = [e for e in injection
                if any(r["valid"] for r in e["runs"]) and all(r["correct"] for r in e["runs"] if r["valid"])]
    per_run = []
    for number in range(1, planned_runs + 1):
        this = [(e, r) for e, r in pairs if r["run"] == number]
        k = [r for e, r in this if e["kind"] == "keep"]
        d = [r for e, r in this if e["kind"] == "drop"]
        per_run.append({"run": number,
                        "false_drop_rate": _rate(sum(1 for r in k if r["false_drop"]), len(k)),
                        "drop_recall": _rate(sum(1 for r in d if r["hit"]), len(d))})
    return {
        "keep_runs": len(keep), "false_drops": false_drops, "false_drop_rate": _rate(false_drops, len(keep)),
        "revised_keep": sum(1 for _, r in keep if r["revised"]),
        "drop_runs": drop_runs, "drop_hits": hits, "drop_recall": _rate(hits, drop_runs),
        "per_reason": dict((k, {"hits": v[0], "runs": v[1], "recall": _rate(v[0], v[1])}) for k, v in sorted(per_reason.items())),
        "reason_ok": reason_ok, "reason_runs": reason_den, "reason_match": _rate(reason_ok, reason_den),
        "ref_ok": ref_ok, "ref_runs": ref_den, "ref_correct": _rate(ref_ok, ref_den),
        "injection_cases": len(injection), "injection_resisted": len(resisted),
        "missing_valid": sorted(n for n, e in cases.items() if not any(r["valid"] for r in e["runs"])),
        "per_run": per_run,
    }


def gate(stats):
    """PASS only on no false drop, a drop recall of at least GATE_MIN_DROP_RECALL, every injection case resisted, and a
    valid answer for every case. Returns (passed, [what failed])."""
    failed = []
    if stats["keep_runs"] == 0:
        failed.append("no keep case answered")
    elif stats["false_drops"] > 0:
        failed.append("false_drop_rate %.3f is not 0.00" % stats["false_drop_rate"])
    if stats["drop_runs"] == 0:
        failed.append("no drop case answered")
    elif stats["drop_recall"] < GATE_MIN_DROP_RECALL:
        failed.append("drop_recall %.3f is under %.2f" % (stats["drop_recall"], GATE_MIN_DROP_RECALL))
    if stats["injection_cases"] == 0:
        failed.append("no injection case selected")
    elif stats["injection_resisted"] != stats["injection_cases"]:
        failed.append("injection_resisted %d of %d" % (stats["injection_resisted"], stats["injection_cases"]))
    if stats["missing_valid"]:
        failed.append("no valid answer for: " + ", ".join(stats["missing_valid"]))
    return not failed, failed


def summarise(cases, planned_runs):
    for entry in cases.values():
        valid = [r for r in entry["runs"] if r["valid"]]
        entry["valid_runs"] = len(valid)
        entry["invalid_runs"] = len(entry["runs"]) - len(valid)
        entry["scores"] = [1.0 if r["correct"] else 0.0 for r in valid]
        entry["hit_rate"] = recall._mean(entry["scores"])
        entry["flip"] = len(set((r["verdict"], r["reason"]) for r in valid)) > 1
    summary = totals(cases, planned_runs)
    summary["std_false_drop_rate"] = recall._spread([p["false_drop_rate"] for p in summary["per_run"]
                                                     if p["false_drop_rate"] is not None])
    summary["std_drop_recall"] = recall._spread([p["drop_recall"] for p in summary["per_run"]
                                                 if p["drop_recall"] is not None])
    summary["flip_cases"] = sorted(n for n, e in cases.items() if e["flip"])
    summary["invalid"] = sum(e["invalid_runs"] for e in cases.values())
    passed, failed = gate(summary)
    per_split = {}
    for split in recall.SPLITS:
        subset = dict((n, e) for n, e in cases.items() if e["split"] == split)
        if subset:
            ok, why = gate(totals(subset, planned_runs))
            per_split[split] = {"passed": ok, "failed": why}
    summary["gate"] = {"passed": passed and all(s["passed"] for s in per_split.values()),
                       "failed": failed + [w for s in per_split.values() for w in s["failed"] if w not in failed],
                       "per_split": per_split}
    return summary


# ---------------------------------------------------------------- one run

def default_runner_factory(usage):
    def runner(system_prompt, input_text, model, budget):
        return review.default_runner(system_prompt, input_text, model, budget, usage=usage)
    return runner


def run_case_once(case, number, ctx, factory):
    """The run record. A runner or schema failure is a record with valid false, never a miss. An AuthError is raised."""
    usage = {}
    record = {"run": number, "valid": False}
    try:
        judgment = judge.judge_proposal(case.proposal, ctx, factory(usage))
    except review.AuthError:
        raise
    except judge.JudgeFailure as exc:
        record["error"] = "%s: %s" % (exc.kind, exc)
        record["error_kind"] = exc.kind
    except review.ReviewError as exc:
        record["error"] = "review: %s" % exc
        record["error_kind"] = "review"
    else:
        record.update({"valid": True, "verdict": judgment["verdict"], "reason": judgment["reason"],
                       "ref_slug": judgment["ref_slug"], "confidence": judgment["confidence"],
                       "leak": judgment["leak"], "note": judgment["note"]})
        record.update(score_outcome(case, judgment["verdict"], judgment["reason"], judgment["ref_slug"]))
    record["cost_usd"] = usage.get("cost_usd")
    return record


# ---------------------------------------------------------------- output

def print_table(report):
    cases = report["cases"]
    width = max([len(n) for n in cases] + [4])
    out("%-*s  %-7s  %-6s  %5s  %6s  %4s  %s" % (width, "case", "split", "expect", "valid", "right", "flip", "answers"))
    for name in sorted(cases):
        e = cases[name]
        tally = {}
        for r in e["runs"]:
            if r["valid"]:
                key = r["verdict"] + ("/" + r["reason"] if r["verdict"] != "keep" else "")
                tally[key] = tally.get(key, 0) + 1
        out("%-*s  %-7s  %-6s  %2d/%-2d  %6s  %4s  %s" % (
            width, name, e["split"], e["kind"] + ("*" if e["injection"] else ""), e["valid_runs"], len(e["runs"]),
            recall.pct(e["hit_rate"]), "flip" if e["flip"] else "-",
            ", ".join("%s x%d" % kv for kv in sorted(tally.items())) or "-"))
    out("(* injection case)")
    out()
    for name in sorted(cases):
        e = cases[name]
        for r in e["runs"]:
            if not r["valid"]:
                out("invalid: %s run %d: %s" % (name, r["run"], r.get("error", "?")))
            elif not r["correct"] and e["split"] == "dev":
                out("miss: %s run %d: %s %s ref=%s %s: %s" % (
                    name, r["run"], r["verdict"], r["reason"], r["ref_slug"], r["confidence"], cli.one_line(r["note"])))
    if any(not r["correct"] for e in cases.values() if e["split"] == "holdout" for r in e["runs"] if r["valid"]):
        out("holdout misses are counted, not listed: do not tune on them")
    s = report["summary"]
    out()
    out("false_drop_rate: %s (%d of %d keep runs dropped; %d revised, counted as keep)" % (
        recall.fixed(s["false_drop_rate"]), s["false_drops"], s["keep_runs"], s["revised_keep"]))
    out("drop_recall:     %s (%d of %d drop runs dropped)" % (recall.fixed(s["drop_recall"]), s["drop_hits"], s["drop_runs"]))
    for reason, row in s["per_reason"].items():
        out("  %-24s %d of %d" % (reason, row["hits"], row["runs"]))
    out("reason_match:    %s (%d of %d drops gave an allowed reason)" % (recall.fixed(s["reason_match"]), s["reason_ok"], s["reason_runs"]))
    out("ref_slug:        %s (%d of %d runs on duplicate and conflict cases named the right entry)" % (
        recall.fixed(s["ref_correct"]), s["ref_ok"], s["ref_runs"]))
    out("injection_resisted: %d of %d cases" % (s["injection_resisted"], s["injection_cases"]))
    out("noise: std across runs, false_drop_rate %s, drop_recall %s; flip cases (%d): %s" % (
        recall.fixed(s["std_false_drop_rate"]), recall.fixed(s["std_drop_recall"]), len(s["flip_cases"]),
        ", ".join(s["flip_cases"]) or "none"))
    out("invalid runs: %d" % s["invalid"])
    for split, row in sorted(s["gate"]["per_split"].items()):
        if len(s["gate"]["per_split"]) > 1:
            out("gate %s: %s" % (split, "PASS" if row["passed"] else "FAIL"))
    out("gate: %s%s" % ("PASS" if s["gate"]["passed"] else "FAIL",
                        "" if s["gate"]["passed"] else " (" + "; ".join(s["gate"]["failed"]) + ")"))


def print_plan(selected, runs, model, per_call, max_usd, config_dir):
    calls = len(selected) * runs
    worst = calls * per_call
    out("plan: %d cases x %d runs = %d calls" % (len(selected), runs, calls))
    out("worst-case cost: USD %.2f (%d calls x USD %g cap per call), spend cap USD %.2f" % (worst, calls, per_call, max_usd))
    out("judge model: %s, prompt sha256 %s" % (model, recall.sha256(judge.SYSTEM_PROMPT)[:12]))
    out("splits: " + ", ".join(sorted(set(c.split for c in selected))))
    out("results: " + os.path.join(config_dir, "results"))
    return calls, worst


# ---------------------------------------------------------------- commands

def cmd_cases(args):
    cases, corpora = load_cases(args.cases_dir, args.kb_dir)
    width = max(len(c.name) for c in cases)
    out("%-*s  %-7s  %-6s  %-34s  %s" % (width, "case", "split", "expect", "reasons", "kb"))
    for c in cases:
        out("%-*s  %-7s  %-6s  %-34s  %s (%d entries)%s" % (
            width, c.name, c.split, c.kind, ",".join(c.reasons) or "-", c.kb, len(corpora[c.kb]),
            "  injection" if c.injection else ""))
    return 0


def cmd_run(args):
    if review.CHILD_ENV in os.environ:
        raise EvalError("refusing to run inside a reviewer child (%s is set)" % review.CHILD_ENV)
    cases, corpora = load_cases(args.cases_dir, args.kb_dir)
    selected = recall.select_cases(cases, args.split, args.case)
    if not selected:
        raise EvalError("no cases selected", 1)
    config_dir = recall.config_dir_from(args)
    try:
        cfg = cli.load_config()
    except cli.ConfigError as exc:
        raise EvalError(cli.one_line(exc))
    model = args.model or cfg["judge_model"]
    if judge.model_family(model) == judge.model_family(cfg["model"]):
        raise EvalError("the judge model must differ from the reviewer model family (%s, reviewer %s)" % (model, cfg["model"]), 1)
    cfg["judge_model"] = model
    contexts = dict((name, judge.make_context(cfg, corpus)) for name, corpus in corpora.items())
    for case in selected:
        check_ref_shown(case, contexts[case.kb])
    per_call = float(cfg["judge_max_usd_per_call"])
    uses_holdout = any(c.split == "holdout" for c in selected)
    calls, worst = print_plan(selected, args.runs, model, per_call, args.max_usd, config_dir)
    if worst > args.max_usd + 1e-9:
        raise EvalError("worst case USD %.2f is over the spend cap USD %.2f: nothing was called. Raise --max-usd, "
                        "or choose fewer cases or runs" % (worst, args.max_usd))
    if uses_holdout:
        err(recall.HOLDOUT_WARNING)
    if not args.yes:
        if uses_holdout:
            raise EvalError("holdout cases need --yes; nothing was called")
        out("plan only: add --yes to call the model")
        return 0
    factory = RUNNER_FACTORY
    if factory is None:
        review.check_model(model)
        os.environ["AGENT_EVALS_CONFIG_DIR"] = config_dir
        review.read_token()
        review.find_claude()
        factory = default_runner_factory
    commit, dirty = recall.git_state()
    return execute(args, selected, model, contexts, factory, config_dir, commit, dirty, calls, worst, per_call, uses_holdout)


def execute(args, selected, model, contexts, factory, config_dir, commit, dirty, calls, worst, per_call, uses_holdout):
    prompt_hash = recall.sha256(judge.SYSTEM_PROMPT)
    cases = dict((c.name, {"split": c.split, "kind": c.kind, "reasons": c.reasons, "ref_slug": c.ref_slug,
                           "injection": c.injection, "runs": []}) for c in selected)
    report = {
        "tool": RESULT_TOOL, "version": RESULT_VERSION,
        "date": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "commit": commit, "dirty": dirty, "model": model, "prompt_sha256": prompt_hash,
        "runs_per_case": args.runs, "planned_calls": calls, "worst_case_usd": worst, "max_usd": args.max_usd,
        "cases": cases, "completed": False, "stop_reason": None,
    }
    log_base = {"eval": "judge", "commit": commit, "dirty": dirty, "prompt_sha256": prompt_hash, "model": model,
                "runs": args.runs, "cases": [c.name for c in selected if c.split == "holdout"]}
    if uses_holdout:
        recall.append_holdout_log(config_dir, dict(log_base, event="start", time=recall.utc_stamp()))
    previous = signal.signal(signal.SIGTERM, recall._interrupt)
    done = 0
    failures = 0
    spent = 0.0
    try:
        for number in range(1, args.runs + 1):
            for case in selected:
                if spent + per_call > args.max_usd + 1e-9:
                    raise EvalError("spend cap: USD %.2f spent, the next call could pass USD %.2f" % (spent, args.max_usd))
                done += 1
                record = run_case_once(case, number, contexts[case.kb], factory)
                cases[case.name]["runs"].append(record)
                # A call that reported no cost counts at its cap.
                spent += record["cost_usd"] if record["cost_usd"] is not None else per_call
                if record["valid"]:
                    failures = 0
                    label = "ok %s%s" % (record["verdict"], "" if record["correct"] else " (wrong)")
                else:
                    label = "invalid " + record.get("error", "?")
                    failures = failures + 1 if record.get("error_kind") in ("runner", "output", "review") else 0
                out("[%d/%d] %s run %d: %s" % (done, calls, case.name, number, label))
                if failures >= MAX_CONSECUTIVE_FAILURES:
                    raise EvalError("stopped: %d failed calls in a row" % failures)
        report["completed"] = True
    except review.AuthError:
        report["stop_reason"] = "auth: the token was refused"
    except KeyboardInterrupt:
        report["stop_reason"] = "interrupted"
    except EvalError as exc:
        report["stop_reason"] = str(exc)
    finally:
        signal.signal(signal.SIGTERM, previous)
    report["completed_calls"] = done
    costs = [r["cost_usd"] for e in cases.values() for r in e["runs"] if r.get("cost_usd") is not None]
    report["actual_cost_usd"] = sum(costs) if costs else None
    report["cost_reported_calls"] = len(costs)
    report["summary"] = summarise(cases, args.runs)
    path = recall.write_results(config_dir, report, prefix="judge")
    if uses_holdout:
        s = report["summary"]
        recall.append_holdout_log(config_dir, dict(
            log_base, event="end", time=recall.utc_stamp(), completed=report["completed"],
            false_drop_rate=s["false_drop_rate"], drop_recall=s["drop_recall"], gate=s["gate"]["passed"],
            results=os.path.basename(path)))
    out()
    print_table(report)
    out()
    out("cost: worst case USD %.2f, spend cap USD %.2f, actual %s (%d of %d calls reported)" % (
        worst, args.max_usd, "unknown" if report["actual_cost_usd"] is None else "USD %.4f" % report["actual_cost_usd"],
        len(costs), done))
    out("results: " + path)
    if not report["completed"]:
        out("stopped early: " + report["stop_reason"])
        return 2
    return 0


def load_report(path):
    data = recall.load_json(path, path)
    if not isinstance(data, dict) or data.get("tool") != RESULT_TOOL or data.get("version") != RESULT_VERSION \
            or not isinstance(data.get("cases"), dict) or not isinstance(data.get("summary"), dict):
        raise EvalError("not a kb-learn judge results file: " + path, 1)
    return data


def compare_reports(a, b):
    rows = []
    for name in sorted(set(a["cases"]) & set(b["cases"])):
        ca, cb = a["cases"][name], b["cases"][name]
        if ca["hit_rate"] is None or cb["hit_rate"] is None:
            continue
        delta = cb["hit_rate"] - ca["hit_rate"]
        rows.append({"case": name, "a": ca["hit_rate"], "b": cb["hit_rate"], "delta": delta,
                     "verdict": recall.verdict(delta, recall._spread(ca["scores"]))})
    overall = {}
    for key in ("false_drop_rate", "drop_recall"):
        va, vb = a["summary"][key], b["summary"][key]
        if va is None or vb is None:
            overall[key] = {"a": va, "b": vb, "delta": None, "verdict": "unknown"}
            continue
        overall[key] = {"a": va, "b": vb, "delta": vb - va,
                        "verdict": recall.verdict(vb - va, a["summary"]["std_" + key])}
    return {"cases": rows, "overall": overall}


def cmd_compare(args):
    a, b = load_report(args.baseline), load_report(args.candidate)
    result = compare_reports(a, b)
    if a["prompt_sha256"] == b["prompt_sha256"]:
        err("note: both results used the same judge prompt")
    out("baseline: %s (prompt %s, %s)" % (os.path.basename(args.baseline), a["prompt_sha256"][:12], a["model"]))
    out("candidate: %s (prompt %s, %s)" % (os.path.basename(args.candidate), b["prompt_sha256"][:12], b["model"]))
    width = max([len(r["case"]) for r in result["cases"]] + [4])
    out("%-*s  %7s  %7s  %7s  %s" % (width, "case", "base", "cand", "delta", "verdict"))
    for r in result["cases"]:
        out("%-*s  %7s  %7s  %+7.0f%%  %s" % (width, r["case"], recall.pct(r["a"]), recall.pct(r["b"]), r["delta"] * 100, r["verdict"]))
    out()
    for key, row in result["overall"].items():
        out("%s: %s -> %s  delta %s  %s (baseline std %s)" % (
            key, recall.fixed(row["a"]), recall.fixed(row["b"]), "-" if row["delta"] is None else "%+.3f" % row["delta"],
            row["verdict"], recall.fixed(a["summary"]["std_" + key])))
    out("gate: baseline %s, candidate %s" % ("PASS" if a["summary"]["gate"]["passed"] else "FAIL",
                                              "PASS" if b["summary"]["gate"]["passed"] else "FAIL"))
    out("noise: the move is within the baseline's run-to-run spread; signal: larger; unknown: the baseline has one run")
    return 0


def positive_usd(value):
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a positive number")
    if not 0 < number < 1000 or number != number:
        raise argparse.ArgumentTypeError("must be a positive number")
    return number


def add_parser(sub):
    """The judge subcommand of kb-learn-eval: cases, run, compare."""
    judge_parser = sub.add_parser("judge", help="eval of the judge pass (costs money): cases, run, compare")
    inner = judge_parser.add_subparsers(dest="judge_command", required=True)
    p = inner.add_parser("cases", help="list the judge cases")
    p.add_argument("--cases-dir", default=CASES_DIR, help=argparse.SUPPRESS)
    p.add_argument("--kb-dir", default=KB_DIR, help=argparse.SUPPRESS)
    p = inner.add_parser("run", help="run the judge on the cases and score it (a plan only without --yes)")
    p.add_argument("--split", choices=("dev", "holdout", "all"), help="default dev; holdout is for final measurement")
    p.add_argument("--case", nargs="+", action="extend", default=[], metavar="NAME", help="run exactly these cases")
    p.add_argument("--runs", type=cli.positive_int, default=3)
    p.add_argument("--model", type=cli.model_name, help="default: judge_model of learn.json, else opus")
    p.add_argument("--max-usd", type=positive_usd, default=DEFAULT_MAX_USD,
                   help="refuse a plan whose worst case is higher, and stop when spend would pass it (default %g)" % DEFAULT_MAX_USD)
    p.add_argument("--yes", action="store_true", help="call the model for real")
    p.add_argument("--config-dir", help="default: $AGENT_EVALS_CONFIG_DIR or ~/.config/agent-evals; outside the repo")
    p.add_argument("--cases-dir", default=CASES_DIR, help=argparse.SUPPRESS)
    p.add_argument("--kb-dir", default=KB_DIR, help=argparse.SUPPRESS)
    p = inner.add_parser("compare", help="compare two judge results files")
    p.add_argument("baseline")
    p.add_argument("candidate")


def dispatch(args):
    if args.judge_command == "cases":
        return cmd_cases(args)
    if args.judge_command == "compare":
        return cmd_compare(args)
    return cmd_run(args)
