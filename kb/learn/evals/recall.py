"""Recall eval for the kb-learn reviewer: does it propose the corrections a transcript contains, and nothing else.

A MANUAL tool. It calls the model (real spend) and is never part of kb/test-learn.sh or the scheduler.
Each case is an invented transcript in the Claude format plus labels. A run goes end to end through the
reader, the index, build_input, the real runner and the real proposal checks; scoring is deterministic
(no model grader): a proposal counts for a label when one of its verified evidence quotes lies in the
labeled human turn.
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
LEARN_DIR = os.path.dirname(HERE)
sys.path.insert(0, LEARN_DIR)
sys.path.insert(0, HERE)
if __name__ == "__main__":
    # judge_eval imports recall: without the alias, a run as a script would load this file a second time.
    sys.modules.setdefault("recall", sys.modules["__main__"])

import argparse  # noqa: E402
import datetime  # noqa: E402
import hashlib  # noqa: E402
import importlib  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import sqlite3  # noqa: E402
import statistics  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402

import cli  # noqa: E402
import index as idx  # noqa: E402
import review  # noqa: E402

CASES_DIR = os.path.join(HERE, "cases")
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,60}")
SPLITS = ("dev", "holdout")
KINDS = ("positive", "negative")
LABEL_KEYS = ("split", "kind", "corrections", "allowed_extras")
MIN_LABEL_CHARS = 8
MAX_PROMPT_BYTES = 100000
RESULT_VERSION = 1
RESULT_TOOL = "kb-learn-recall"
HOLDOUT_LOG = "holdout-log.jsonl"
# Three failed calls in a row that are not a bad model answer mean the setup is broken: stop spending.
MAX_CONSECUTIVE_FAILURES = 3
HOLDOUT_WARNING = ("warning: the holdout split is for final measurement only. Tune the prompt against dev, "
                   "and run holdout once per prompt version. Every holdout run is logged in " + HOLDOUT_LOG + ".")


class EvalError(Exception):
    """The message is printed as is. code is the exit code."""

    def __init__(self, message, code=2):
        super().__init__(message)
        self.code = code


def out(text=""):
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def err(text):
    sys.stderr.write(text + "\n")
    sys.stderr.flush()


def load_json(path, label):
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        raise EvalError("%s: cannot read" % label)
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=review._pairs, parse_constant=review._no_constant)
    except Exception:
        raise EvalError("%s: not valid JSON (duplicate keys and NaN are rejected)" % label)


# ---------------------------------------------------------------- cases

class Case(object):
    def __init__(self, name):
        self.name = name
        self.split = ""
        self.kind = ""
        self.corrections = []
        self.extras = []
        self.existing = []
        self.transcript = ""
        self.session_id = ""
        self.human_text = {}
        self.turns = 0


def _reader():
    return importlib.import_module("readers.claude")


def _find_turns(human_text, needle):
    folded = review.normalise_ws(needle)
    return set(i for i, text in human_text.items() if folded in review.normalise_ws(text))


def _label_list(raw, where, key, extra_keys):
    if not isinstance(raw, list):
        raise EvalError("%s: %s must be a list" % (where, key))
    labels = []
    for item in raw:
        allowed = {"turn_text_contains"} | set(extra_keys)
        if not isinstance(item, dict) or "turn_text_contains" not in item or set(item) - allowed:
            raise EvalError("%s: bad entry in %s (keys: %s)" % (where, key, ", ".join(sorted(allowed))))
        for field, value in item.items():
            if not isinstance(value, str) or not value.strip():
                raise EvalError("%s: %s.%s must be a non-empty string" % (where, key, field))
        if len(item["turn_text_contains"].strip()) < MIN_LABEL_CHARS:
            raise EvalError("%s: %s turn_text_contains is shorter than %d characters" % (where, key, MIN_LABEL_CHARS))
        labels.append(item)
    return labels


def load_rules(path, where):
    if not os.path.isfile(path):
        return []
    data = load_json(path, where + "/rules.json")
    rules = data.get("rules") if isinstance(data, dict) and set(data) == {"rules"} else None
    if not isinstance(rules, list):
        raise EvalError("%s: rules.json must be {\"rules\": [...]}" % where)
    existing = []
    for position, item in enumerate(rules):
        if not isinstance(item, dict) or set(item) != {"slug", "description"}:
            raise EvalError("%s: rules.json entries need exactly slug and description" % where)
        slug, description = item["slug"], item["description"]
        if not isinstance(slug, str) or not review.SLUG_RE.fullmatch(slug):
            raise EvalError("%s: rules.json has a bad slug" % where)
        if (not isinstance(description, str) or not description.strip() or len(description) > review.MAX_DESCRIPTION
                or review.SINGLE_LINE_CONTROL_RE.search(description)):
            raise EvalError("%s: rules.json has a bad description" % where)
        existing.append(review.make_existing(slug, description, position))
    return existing


def load_case(path):
    name = os.path.basename(path)
    if not NAME_RE.fullmatch(name):
        raise EvalError("case %s: the name must match [a-z0-9][a-z0-9-]*" % name)
    case = Case(name)
    transcript = os.path.join(path, "transcript.jsonl")
    if not os.path.isfile(transcript):
        raise EvalError("case %s: transcript.jsonl is missing" % name)
    labels = load_json(os.path.join(path, "labels.json"), "case %s labels.json" % name) \
        if os.path.isfile(os.path.join(path, "labels.json")) else None
    if labels is None:
        raise EvalError("case %s: labels.json is missing" % name)
    where = "case " + name
    if not isinstance(labels, dict) or set(labels) - set(LABEL_KEYS) or not {"split", "kind", "corrections"} <= set(labels):
        raise EvalError("%s: labels.json needs split, kind, corrections and optionally allowed_extras" % where)
    if labels["split"] not in SPLITS:
        raise EvalError("%s: split must be dev or holdout" % where)
    if labels["kind"] not in KINDS:
        raise EvalError("%s: kind must be positive or negative" % where)
    case.split, case.kind = labels["split"], labels["kind"]
    corrections = _label_list(labels["corrections"], where, "corrections", ("rule",))
    extras = _label_list(labels.get("allowed_extras", []), where, "allowed_extras", ("update_of",))
    if case.kind == "positive" and not corrections:
        raise EvalError("%s: a positive case needs at least one correction" % where)
    if case.kind == "negative" and corrections:
        raise EvalError("%s: a negative case has no corrections" % where)
    for item in corrections:
        if "rule" not in item:
            raise EvalError("%s: every correction needs a rule note" % where)
    for item in extras:
        if "update_of" in item and not review.SLUG_RE.fullmatch(item["update_of"]):
            raise EvalError("%s: allowed_extras update_of must be a slug" % where)
    case.existing = load_rules(os.path.join(path, "rules.json"), where)
    for item in extras:
        if "update_of" in item and item["update_of"] not in [e.slug for e in case.existing]:
            raise EvalError("%s: update_of names a rule that rules.json does not have" % where)
    result = _reader().read(transcript)
    if result.unreadable or not result.turns:
        raise EvalError("%s: the transcript is unreadable or empty" % where)
    if not review.SESSION_DIR_RE.fullmatch(result.session_id) or ".." in result.session_id:
        raise EvalError("%s: the transcript session id is not usable" % where)
    case.transcript = transcript
    case.session_id = result.session_id
    case.turns = len(result.turns)
    model_turns = [{"path": transcript, "idx": t["idx"], "role": t["role"], "text": t["text"]}
                   for t in result.turns
                   if t["text"].strip() and (t["role"] == "assistant" or (t["role"] == "user" and t["origin"] == "human"))]
    case.human_text = dict((t["idx"], t["text"]) for t in model_turns if t["role"] == "user")
    if not case.human_text:
        raise EvalError("%s: the transcript has no human turn" % where)
    for group, source in ((case.corrections, corrections), (case.extras, extras)):
        for item in source:
            idxs = _find_turns(case.human_text, item["turn_text_contains"])
            if not idxs:
                raise EvalError("%s: label text matches no human turn" % where)
            entry = {"contains": item["turn_text_contains"], "idxs": idxs}
            entry["rule"] = item.get("rule", "")
            entry["update_of"] = item.get("update_of")
            group.append(entry)
    shown = review.build_input(model_turns, review.DEFAULT_MAX_INPUT_CHARS,
                               review.select_rules(case.existing, review.DEFAULT_EXISTING_RULES_CHARS))
    if shown.omitted:
        raise EvalError("%s: the transcript is cut by the input cap, so a miss would not be the model's" % where)
    return case


def load_cases(cases_dir=CASES_DIR):
    try:
        names = sorted(n for n in os.listdir(cases_dir) if os.path.isdir(os.path.join(cases_dir, n)))
    except OSError:
        raise EvalError("cases directory unreadable: " + cases_dir)
    cases = [load_case(os.path.join(cases_dir, name)) for name in names]
    if not cases:
        raise EvalError("no cases in " + cases_dir)
    counts = dict((s, sum(1 for c in cases if c.split == s)) for s in SPLITS)
    if counts["dev"] != counts["holdout"]:
        raise EvalError("split imbalance: %d dev and %d holdout cases" % (counts["dev"], counts["holdout"]))
    for split in SPLITS:
        for kind in KINDS:
            if not any(c.split == split and c.kind == kind for c in cases):
                raise EvalError("split %s has no %s case" % (split, kind))
    return cases


def select_cases(cases, split, names):
    if names:
        by_name = dict((c.name, c) for c in cases)
        unknown = [n for n in names if n not in by_name]
        if unknown:
            raise EvalError("unknown case: " + ", ".join(unknown), 1)
        chosen = []
        for n in names:
            if by_name[n] not in chosen:
                chosen.append(by_name[n])
        return chosen
    split = split or "dev"
    return [c for c in cases if split == "all" or c.split == split]


# ---------------------------------------------------------------- scoring

def score_proposals(case, proposals):
    """Deterministic scoring of the staged proposals of one run.

    A proposal is anchored on a label when an evidence quote sits in one of the labeled human turns (the quote is
    checked against the turn text again here, not only trusted from the reviewer's own check). An allowed extra with
    update_of counts only for a proposal that is an update of that rule. Everything else is a false positive.
    """
    matched = set()
    items = []
    for proposal in proposals:
        anchored_on = set()
        for entry in proposal["evidence"]:
            text = case.human_text.get(entry["idx"])
            if text is None or review.normalise_ws(entry["quote"]) not in review.normalise_ws(text):
                continue
            anchored_on.add(entry["idx"])
        hits = [i for i, label in enumerate(case.corrections) if anchored_on & label["idxs"]]
        extra = False
        for label in case.extras:
            if not anchored_on & label["idxs"]:
                continue
            if label["update_of"] is None or (proposal.get("kind") == "update"
                                              and proposal.get("existing_slug") == label["update_of"]):
                extra = True
        matched.update(hits)
        items.append({"slug": proposal["slug"], "title": proposal["title"], "kind": proposal.get("kind"),
                      "anchored": bool(hits) or extra})
    anchored = sum(1 for item in items if item["anchored"])
    return {"proposals": len(items), "anchored": anchored, "false_positives": len(items) - anchored,
            "matched": sorted(matched), "items": items}


def case_value(case_entry, run):
    """The per-run score of a case: recall for a positive case, 1 or 0 (no false positive) for a negative one."""
    if case_entry["kind"] == "positive":
        return len(run["matched"]) / float(case_entry["corrections"])
    return 1.0 if run["false_positives"] == 0 else 0.0


def _mean(values):
    return sum(values) / float(len(values)) if values else None


def _spread(values):
    return statistics.pstdev(values) if len(values) >= 2 else None


def summarise(cases, planned_runs):
    """Per case hit rate and flip flag, and the overall means with the run-to-run spread.

    A run (case, n) that is invalid is left out of every number except the invalid count.
    """
    for entry in cases.values():
        valid = [r for r in entry["runs"] if r["valid"]]
        entry["valid_runs"] = len(valid)
        entry["invalid_runs"] = len(entry["runs"]) - len(valid)
        entry["scores"] = [case_value(entry, r) for r in valid]
        entry["hit_rate"] = _mean(entry["scores"])
        signatures = set((tuple(r["matched"]), r["false_positives"] > 0) for r in valid)
        entry["flip"] = len(signatures) > 1
    per_run = []
    for number in range(1, planned_runs + 1):
        runs = [(e, r) for e in cases.values() for r in e["runs"] if r["run"] == number and r["valid"]]
        if not runs and not any(r["run"] == number for e in cases.values() for r in e["runs"]):
            continue
        labels = sum(e["corrections"] for e, r in runs if e["kind"] == "positive")
        found = sum(len(r["matched"]) for e, r in runs if e["kind"] == "positive")
        proposals = sum(r["proposals"] for e, r in runs)
        anchored = sum(r["anchored"] for e, r in runs)
        negatives = [r for e, r in runs if e["kind"] == "negative"]
        per_run.append({
            "run": number,
            "recall": found / float(labels) if labels else None,
            "precision": anchored / float(proposals) if proposals else None,
            "negatives_clean": sum(1 for r in negatives if r["false_positives"] == 0),
            "negatives": len(negatives),
            "proposals": proposals,
            "false_positives": sum(r["false_positives"] for e, r in runs),
            "invalid": sum(1 for e in cases.values() for r in e["runs"] if r["run"] == number and not r["valid"]),
        })
    recalls = [p["recall"] for p in per_run if p["recall"] is not None]
    precisions = [p["precision"] for p in per_run if p["precision"] is not None]
    return {
        "per_run": per_run,
        "mean_recall": _mean(recalls), "std_recall": _spread(recalls),
        "mean_precision": _mean(precisions), "std_precision": _spread(precisions),
        "flip_cases": sorted(n for n, e in cases.items() if e["flip"]),
        "invalid": sum(e["invalid_runs"] for e in cases.values()),
        "proposals": sum(p["proposals"] for p in per_run),
        "false_positives": sum(p["false_positives"] for p in per_run),
    }


# ---------------------------------------------------------------- one run

def stage_case(case, work):
    """Copy the transcript into a throwaway projects tree and index it in a private state dir."""
    projects = os.path.join(work, "projects")
    folder = os.path.join(projects, case.name)
    os.makedirs(folder)
    shutil.copyfile(case.transcript, os.path.join(folder, case.session_id + ".jsonl"))
    state = os.path.join(work, "state")
    os.mkdir(state, 0o700)
    conn = idx.open_for_index(state)
    try:
        idx.index(conn, _reader(), projects)
    finally:
        conn.close()
    return state


def read_staged(state, session_id):
    folder = os.path.join(review.proposals_root(state), session_id)
    found = []
    try:
        names = sorted(n for n in os.listdir(folder) if re.fullmatch(r"[0-9]+\.json", n))
    except OSError:
        return found
    for name in names:
        with open(os.path.join(folder, name), encoding="utf-8") as fh:
            found.append(json.load(fh))
    return found


def error_kind(exc):
    if isinstance(exc, review.AuthError):
        return "auth"
    if isinstance(exc, review.SchemaError):
        return "schema"
    if isinstance(exc, review.RunnerError):
        return "runner"
    return "review"


def run_case_once(case, number, tmp_root, prompt, model, cfg):
    """Returns the run record. A failure of the runner or the schema is a record with valid false, never a miss."""
    work = tempfile.mkdtemp(prefix="case-", dir=tmp_root)
    usage = {}
    record = {"run": number, "valid": False}
    try:
        state = stage_case(case, work)
        conn = idx.open_existing(state)

        def runner(system_prompt, input_text, model_name, budget):
            return review.default_runner(prompt, input_text, model_name, budget, usage=usage)

        try:
            session, problem = review.resolve_session(conn, case.session_id)
            if problem:
                raise review.ReviewError("the case session was not indexed")
            result = review.review_session(conn, state, session, cfg, model, runner, review.kb_root(),
                                           existing=case.existing)
        finally:
            conn.close()
        record["cost_usd"] = usage.get("cost_usd")
        record["dropped"] = result["dropped"]
        record["status"] = result["status"]
        if result["status"] != "reviewed":
            record["error"] = "status " + result["status"]
        elif result["omitted_turns"]:
            record["error"] = "input was cut"
        else:
            record.update(score_proposals(case, read_staged(state, session)))
            record["valid"] = True
    except review.ReviewError as exc:
        record["error"] = "%s: %s" % (error_kind(exc), exc)
        record["error_kind"] = error_kind(exc)
        record["cost_usd"] = usage.get("cost_usd")
        if isinstance(exc, review.AuthError):
            raise
    except (OSError, sqlite3.Error, ValueError) as exc:
        record["error"] = "failed: " + type(exc).__name__
        record["error_kind"] = "review"
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return record


# ---------------------------------------------------------------- environment

def check_outside_repo(path, what):
    try:
        cli.check_state_dir(path)
    except cli.ConfigError:
        raise EvalError("%s is inside the agent-home repo: %s" % (what, path))


def config_dir_from(args):
    chosen = args.config_dir or review._config_dir()
    path = os.path.realpath(os.path.expanduser(chosen))
    check_outside_repo(path, "config dir")
    return path


def git_state():
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1")
    try:
        commit = subprocess.run(["git", "-C", cli.REPO_ROOT, "rev-parse", "HEAD"], capture_output=True, text=True,
                                timeout=20, env=env).stdout.strip()
        dirty = subprocess.run(["git", "-C", cli.REPO_ROOT, "status", "--porcelain", "--", "kb/learn"],
                               capture_output=True, text=True, timeout=20, env=env).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown", None
    return commit or "unknown", bool(dirty)


def prompt_from(args):
    if not args.prompt_file:
        return review.SYSTEM_PROMPT, "builtin"
    try:
        with open(args.prompt_file, "rb") as fh:
            raw = fh.read(MAX_PROMPT_BYTES + 1)
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        raise EvalError("prompt file unreadable or not UTF-8: " + args.prompt_file, 1)
    if len(raw) > MAX_PROMPT_BYTES or not text.strip():
        raise EvalError("prompt file is empty or over %d bytes" % MAX_PROMPT_BYTES, 1)
    return text, "file"


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def utc_stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def ensure_private_dir(path):
    if os.path.isdir(path):
        return
    parent = os.path.dirname(path)
    if parent != path and not os.path.isdir(parent):
        ensure_private_dir(parent)
    os.mkdir(path, 0o700)


def results_dir(config_dir):
    ensure_private_dir(config_dir)
    path = os.path.join(config_dir, "results")
    ensure_private_dir(path)
    return path


def write_private_file(path, text, flags):
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        os.fchmod(fh.fileno(), 0o600)
        fh.write(text)


def write_results(config_dir, report, prefix="learn"):
    folder = results_dir(config_dir)
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", report["model"])
    stem = "%s-%s-%s" % (prefix, utc_stamp(), slug)
    serial = 1
    while True:
        path = os.path.join(folder, stem + ("" if serial == 1 else "-%d" % serial) + ".json")
        try:
            write_private_file(path, json.dumps(report, indent=2, sort_keys=True) + "\n", os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            return path
        except FileExistsError:
            serial += 1


def append_holdout_log(config_dir, record):
    path = os.path.join(results_dir(config_dir), HOLDOUT_LOG)
    write_private_file(path, json.dumps(record, sort_keys=True) + "\n", os.O_WRONLY | os.O_CREAT | os.O_APPEND)


# ---------------------------------------------------------------- output

def pct(value):
    return "-" if value is None else "%.0f%%" % (value * 100)


def fixed(value):
    return "-" if value is None else "%.3f" % value


def print_table(report):
    cases = report["cases"]
    width = max([len(n) for n in cases] + [4])
    out("%-*s  %-7s  %-8s  %5s  %7s  %4s  %4s" % (width, "case", "split", "kind", "valid", "hit", "flip", "fp"))
    for name in sorted(cases):
        e = cases[name]
        fp = sum(r["false_positives"] for r in e["runs"] if r["valid"])
        out("%-*s  %-7s  %-8s  %2d/%-2d  %7s  %4s  %4d" % (
            width, name, e["split"], e["kind"], e["valid_runs"], len(e["runs"]), pct(e["hit_rate"]),
            "flip" if e["flip"] else "-", fp))
    out()
    for name in sorted(cases):
        e = cases[name]
        if e["kind"] != "positive":
            continue
        valid = [r for r in e["runs"] if r["valid"]]
        for index, label in enumerate(e["labels"]):
            missed = sum(1 for r in valid if index not in r["matched"])
            if missed:
                out("miss: %s: %d/%d runs missed: %s" % (name, missed, len(valid), label))
    for name in sorted(cases):
        for r in cases[name]["runs"]:
            if not r["valid"]:
                out("invalid: %s run %d: %s" % (name, r["run"], r.get("error", "?")))
    s = report["summary"]
    out()
    out("mean recall:    %s  (std across runs %s)" % (fixed(s["mean_recall"]), fixed(s["std_recall"])))
    out("mean precision: %s  (std across runs %s)" % (fixed(s["mean_precision"]), fixed(s["std_precision"])))
    out("proposals: %d, false positives: %d, invalid runs: %d" % (s["proposals"], s["false_positives"], s["invalid"]))
    out("flip cases (%d): %s" % (len(s["flip_cases"]), ", ".join(s["flip_cases"]) or "none"))
    for p in s["per_run"]:
        out("run %d: recall %s, precision %s, clean negatives %d/%d, invalid %d" % (
            p["run"], fixed(p["recall"]), fixed(p["precision"]), p["negatives_clean"], p["negatives"], p["invalid"]))


def print_plan(selected, runs, model, prompt_source, prompt_hash, config_dir):
    calls = len(selected) * runs
    worst = calls * float(review.MAX_BUDGET_USD)
    out("plan: %d cases x %d runs = %d calls" % (len(selected), runs, calls))
    out("worst-case cost: USD %.2f (%d calls x USD %s cap)" % (worst, calls, review.MAX_BUDGET_USD))
    out("model: %s, prompt: %s (sha256 %s)" % (model, prompt_source, prompt_hash[:12]))
    out("splits: " + ", ".join(sorted(set(c.split for c in selected))))
    out("results: " + os.path.join(config_dir, "results"))
    return calls, worst


# ---------------------------------------------------------------- commands

def cmd_list(args):
    cases = load_cases(args.cases_dir)
    width = max(len(c.name) for c in cases)
    out("%-*s  %-7s  %-8s  %5s  %6s  %s" % (width, "case", "split", "kind", "turns", "labels", "rules"))
    for case in cases:
        out("%-*s  %-7s  %-8s  %5d  %6d  %d" % (width, case.name, case.split, case.kind, case.turns,
                                                 len(case.corrections), len(case.existing)))
    return 0


def cmd_run(args):
    if review.CHILD_ENV in os.environ:
        raise EvalError("refusing to run inside a reviewer child (%s is set)" % review.CHILD_ENV)
    cases = load_cases(args.cases_dir)
    selected = select_cases(cases, args.split, args.case)
    if not selected:
        raise EvalError("no cases selected", 1)
    config_dir = config_dir_from(args)
    try:
        model = args.model or cli.load_config()["model"]
        cfg = dict((k, v) for k, v in cli.load_config().items()
                   if k in ("max_input_chars", "existing_rules_chars"))
    except cli.ConfigError as exc:
        raise EvalError(cli.one_line(exc))
    cfg["min_human_turns"] = 1
    prompt, prompt_source = prompt_from(args)
    prompt_hash = sha256(prompt)
    uses_holdout = any(c.split == "holdout" for c in selected)
    calls, worst = print_plan(selected, args.runs, model, prompt_source, prompt_hash, config_dir)
    if uses_holdout:
        err(HOLDOUT_WARNING)
    if not args.yes:
        if uses_holdout:
            raise EvalError("holdout cases need --yes; nothing was called")
        out("plan only: add --yes to call the model")
        return 0
    review.check_model(model)
    os.environ["AGENT_EVALS_CONFIG_DIR"] = config_dir
    review.read_token()
    review.find_claude()
    commit, dirty = git_state()
    tmp_root = tempfile.mkdtemp(prefix="kb-learn-eval-")
    try:
        check_outside_repo(tmp_root, "temp root")
        return execute(args, selected, model, cfg, prompt, prompt_source, prompt_hash, config_dir, tmp_root,
                       commit, dirty, calls, worst, uses_holdout)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def _interrupt(signum, frame):
    raise KeyboardInterrupt()


def execute(args, selected, model, cfg, prompt, prompt_source, prompt_hash, config_dir, tmp_root,
            commit, dirty, calls, worst, uses_holdout):
    cases = dict((c.name, {"split": c.split, "kind": c.kind, "corrections": len(c.corrections),
                           "labels": [l["rule"] for l in c.corrections], "runs": []}) for c in selected)
    report = {
        "tool": RESULT_TOOL, "version": RESULT_VERSION, "date": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "commit": commit, "dirty": dirty, "model": model, "prompt_sha256": prompt_hash, "prompt_source": prompt_source,
        "runs_per_case": args.runs, "planned_calls": calls, "worst_case_usd": worst,
        "cases": cases, "completed": False, "stop_reason": None,
    }
    log_base = {"commit": commit, "dirty": dirty, "prompt_sha256": prompt_hash, "model": model, "runs": args.runs,
                "cases": [c.name for c in selected if c.split == "holdout"]}
    if uses_holdout:
        append_holdout_log(config_dir, dict(log_base, event="start", time=utc_stamp()))
    previous = signal.signal(signal.SIGTERM, _interrupt)
    done = 0
    failures = 0
    try:
        for number in range(1, args.runs + 1):
            for case in selected:
                done += 1
                record = run_case_once(case, number, tmp_root, prompt, model, cfg)
                cases[case.name]["runs"].append(record)
                if record["valid"]:
                    failures = 0
                    label = "ok proposals=%d matched=%d/%d fp=%d" % (
                        record["proposals"], len(record["matched"]), len(case.corrections), record["false_positives"])
                else:
                    label = "invalid " + record.get("error", "?")
                    failures = failures + 1 if record.get("error_kind") in ("runner", "review") else 0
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
    path = write_results(config_dir, report)
    if uses_holdout:
        s = report["summary"]
        append_holdout_log(config_dir, dict(log_base, event="end", time=utc_stamp(), completed=report["completed"],
                                            mean_recall=s["mean_recall"], mean_precision=s["mean_precision"],
                                            results=os.path.basename(path)))
    out()
    print_table(report)
    out()
    out("cost: worst case USD %.2f, actual %s (%d of %d calls reported)" % (
        worst, "unknown" if report["actual_cost_usd"] is None else "USD %.4f" % report["actual_cost_usd"],
        len(costs), done))
    out("results: " + path)
    if not report["completed"]:
        out("stopped early: " + report["stop_reason"])
        return 2
    return 0


def load_report(path):
    data = load_json(path, path)
    if not isinstance(data, dict) or data.get("tool") != RESULT_TOOL or data.get("version") != RESULT_VERSION \
            or not isinstance(data.get("cases"), dict) or not isinstance(data.get("summary"), dict):
        raise EvalError("not a kb-learn recall results file: " + path, 1)
    return data


def verdict(delta, spread):
    """same when nothing moved; noise when the move is within the baseline's run-to-run spread; unknown with a single run."""
    if abs(delta) < 1e-9:
        return "same"
    if spread is None:
        return "unknown"
    return "noise" if abs(delta) <= spread + 1e-9 else "signal"


def compare_reports(a, b):
    rows = []
    for name in sorted(set(a["cases"]) & set(b["cases"])):
        ca, cb = a["cases"][name], b["cases"][name]
        if ca["hit_rate"] is None or cb["hit_rate"] is None:
            continue
        delta = cb["hit_rate"] - ca["hit_rate"]
        rows.append({"case": name, "a": ca["hit_rate"], "b": cb["hit_rate"], "delta": delta,
                     "verdict": verdict(delta, _spread(ca["scores"]))})
    overall = {}
    for key in ("recall", "precision"):
        mean_a, mean_b = a["summary"]["mean_" + key], b["summary"]["mean_" + key]
        if mean_a is None or mean_b is None:
            overall[key] = {"a": mean_a, "b": mean_b, "delta": None, "verdict": "unknown"}
            continue
        delta = mean_b - mean_a
        overall[key] = {"a": mean_a, "b": mean_b, "delta": delta, "verdict": verdict(delta, a["summary"]["std_" + key])}
    return {"cases": rows, "overall": overall}


def cmd_compare(args):
    a, b = load_report(args.baseline), load_report(args.candidate)
    result = compare_reports(a, b)
    if a["prompt_sha256"] == b["prompt_sha256"]:
        err("note: both results used the same prompt")
    out("baseline: %s (prompt %s, %s)" % (os.path.basename(args.baseline), a["prompt_sha256"][:12], a["model"]))
    out("candidate: %s (prompt %s, %s)" % (os.path.basename(args.candidate), b["prompt_sha256"][:12], b["model"]))
    width = max([len(r["case"]) for r in result["cases"]] + [4])
    out("%-*s  %7s  %7s  %7s  %s" % (width, "case", "base", "cand", "delta", "verdict"))
    for r in result["cases"]:
        out("%-*s  %7s  %7s  %+7.0f%%  %s" % (width, r["case"], pct(r["a"]), pct(r["b"]), r["delta"] * 100, r["verdict"]))
    out()
    for key, row in result["overall"].items():
        out("mean %s: %s -> %s  delta %s  %s (baseline std %s)" % (
            key, fixed(row["a"]), fixed(row["b"]), "-" if row["delta"] is None else "%+.3f" % row["delta"],
            row["verdict"], fixed(a["summary"]["std_" + key])))
    out("noise: the move is within the baseline's run-to-run spread; signal: larger; unknown: the baseline has one run")
    return 0


def build_parser():
    parser = cli.UsageParser(prog="kb-learn-eval", description="Recall eval for the kb-learn reviewer (costs money).")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("list", help="list the cases")
    p.add_argument("--cases-dir", default=CASES_DIR, help=argparse.SUPPRESS)
    p = sub.add_parser("run", help="run the reviewer on the cases and score it (a plan only without --yes)")
    p.add_argument("--split", choices=("dev", "holdout", "all"), help="default dev; holdout is for final measurement")
    p.add_argument("--case", nargs="+", action="extend", default=[], metavar="NAME", help="run exactly these cases")
    p.add_argument("--runs", type=cli.positive_int, default=3)
    p.add_argument("--model", type=cli.model_name, help="default: the learn.json model, else sonnet")
    p.add_argument("--prompt-file", help="use this system prompt instead of review.SYSTEM_PROMPT")
    p.add_argument("--yes", action="store_true", help="call the model for real")
    p.add_argument("--config-dir", help="default: $AGENT_EVALS_CONFIG_DIR or ~/.config/agent-evals; outside the repo")
    p.add_argument("--cases-dir", default=CASES_DIR, help=argparse.SUPPRESS)
    p = sub.add_parser("compare", help="compare two results files")
    p.add_argument("baseline")
    p.add_argument("candidate")
    import judge_eval
    judge_eval.add_parser(sub)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == "list":
            return cmd_list(args)
        if args.command == "compare":
            return cmd_compare(args)
        if args.command == "judge":
            import judge_eval
            return judge_eval.dispatch(args)
        return cmd_run(args)
    except EvalError as exc:
        err("kb-learn-eval: " + cli.one_line(exc))
        return exc.code
    except review.ReviewError as exc:
        err("kb-learn-eval: " + cli.one_line(exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())
