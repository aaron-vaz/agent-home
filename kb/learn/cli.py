"""kb-learn: search past agent session transcripts (local, per machine)."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import argparse  # noqa: E402
import datetime  # noqa: E402
import importlib  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import re  # noqa: E402
import sqlite3  # noqa: E402

import decide  # noqa: E402
import index as idx  # noqa: E402
import judge  # noqa: E402
import notify  # noqa: E402
import notify_setup  # noqa: E402
import review  # noqa: E402
import run  # noqa: E402
import schedule  # noqa: E402
import tokenmeta  # noqa: E402
from normalize import clean_text  # noqa: E402

HERE = os.path.dirname(os.path.realpath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
HARNESS_RE = re.compile(r"^[a-z][a-z0-9_]*$")
SNIPPET_MAX = 240


class ConfigError(Exception):
    pass


def err(msg):
    sys.stderr.write(msg + "\n")


def safe(value):
    return clean_text(str(value))


def one_line(value):
    return re.sub(r"[\r\n\t]+", " ", clean_text(str(value)))


def _pairs(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError("duplicate key")
        seen[key] = value
    return seen


def _no_constant(name):
    raise ValueError("non-finite number")


def load_config():
    path = os.path.expanduser("~/.config/agent-home/learn.json")
    cfg = {"harness": "claude", "transcripts_root": None, "model": review.DEFAULT_MODEL,
           "max_input_chars": review.DEFAULT_MAX_INPUT_CHARS, "min_human_turns": review.DEFAULT_MIN_HUMAN_TURNS,
           "existing_rules_chars": review.DEFAULT_EXISTING_RULES_CHARS}
    for key, limits in run.RUN_LIMITS.items():
        cfg[key] = limits[0]
    cfg.update({"judge_enabled": judge.DEFAULT_ENABLED, "judge_model": judge.DEFAULT_MODEL})
    for key, limits in judge.JUDGE_LIMITS.items():
        cfg[key] = limits[0]
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except FileNotFoundError:
        return cfg
    except OSError:
        raise ConfigError("config unreadable: " + path)
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_no_constant)
    except Exception:
        raise ConfigError("config is not valid JSON (duplicate keys and NaN are rejected): " + path)
    if not isinstance(obj, dict):
        raise ConfigError("config is not a JSON object: " + path)
    unknown = sorted(set(obj) - set(cfg))
    if unknown:
        raise ConfigError("config has unknown keys: " + ", ".join(unknown))
    if "harness" in obj:
        harness = obj["harness"]
        if not isinstance(harness, str) or not HARNESS_RE.match(harness):
            raise ConfigError("config harness must be a harness name string")
        if not os.path.isfile(os.path.join(HERE, "readers", harness + ".py")):
            raise ConfigError("config harness has no reader: " + harness)
        cfg["harness"] = harness
    if "transcripts_root" in obj:
        root = obj["transcripts_root"]
        if not isinstance(root, str) or not root:
            raise ConfigError("config transcripts_root must be a path string")
        cfg["transcripts_root"] = os.path.expanduser(root)
    if "model" in obj:
        model = obj["model"]
        if not isinstance(model, str) or not review.MODEL_RE.fullmatch(model):
            raise ConfigError("config model must be a model name or alias")
        cfg["model"] = model
    for key, low, high in (("max_input_chars", review.MIN_MAX_INPUT_CHARS, review.MAX_MAX_INPUT_CHARS),
                           ("min_human_turns", 1, review.MAX_MIN_HUMAN_TURNS),
                           ("existing_rules_chars", 0, review.MAX_EXISTING_RULES_CHARS)):
        if key in obj:
            value = obj[key]
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise ConfigError("config %s must be an integer from %d to %d" % (key, low, high))
            cfg[key] = value
    for key, (_, low, high) in run.RUN_LIMITS.items():
        if key not in obj:
            continue
        value = obj[key]
        if key == "run_max_usd":
            valid = (isinstance(value, (int, float)) and not isinstance(value, bool)
                     and low <= value <= high)
            if not valid:
                raise ConfigError("config %s must be a number from %s to %s" % (key, low, high))
            cfg[key] = float(value)
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ConfigError("config %s must be an integer from %d to %d" % (key, low, high))
        cfg[key] = value
    load_judge_config(obj, cfg)
    return cfg


def load_judge_config(obj, cfg):
    """The judge_* keys. The judge must be another model family than the reviewer, so an equal pair exits 2 even when the
    judge is off: a config that would break the rule once it is switched on is not accepted."""
    if "judge_enabled" in obj:
        if not isinstance(obj["judge_enabled"], bool):
            raise ConfigError("config judge_enabled must be true or false")
        cfg["judge_enabled"] = obj["judge_enabled"]
    if "judge_model" in obj:
        model = obj["judge_model"]
        if not isinstance(model, str) or not review.MODEL_RE.fullmatch(model):
            raise ConfigError("config judge_model must be a model name or alias")
        cfg["judge_model"] = model
    for key, (_, low, high) in judge.JUDGE_LIMITS.items():
        if key not in obj:
            continue
        value = obj[key]
        if key == "judge_max_usd_per_call":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ConfigError("config %s must be a number from %s to %s" % (key, low, high))
            cfg[key] = float(value)
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ConfigError("config %s must be an integer from %d to %d" % (key, low, high))
        cfg[key] = value
    if judge.model_family(cfg["judge_model"]) == judge.model_family(cfg["model"]):
        raise ConfigError("config judge_model must differ from model (the same model family counts as equal): "
                          "the judge reviews the reviewer with another model. Set judge_model or model to another family")


def state_dir_path(environ=None):
    """The state dir a run in this environment uses. environ={} gives the default the job and the poke use."""
    environ = os.environ if environ is None else environ
    env = environ.get("KB_LEARN_STATE")
    if env:
        base = env
    else:
        xdg = environ.get("XDG_STATE_HOME")
        base = os.path.join(xdg if xdg else os.path.expanduser("~/.local/state"), "agent-home", "learn")
    return os.path.realpath(os.path.expanduser(base))


def _identity(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def check_state_dir(path):
    """Refuse a state dir equal to or below the repo root.

    Compares (st_dev, st_ino) of every existing ancestor, because string paths
    differ in case on case-insensitive filesystems.
    """
    repo = _identity(REPO_ROOT)
    current = os.path.realpath(path)
    while True:
        if repo is not None and _identity(current) == repo:
            raise ConfigError("state dir is inside the agent-home repo: " + path)
        parent = os.path.dirname(current)
        if parent == current:
            return
        current = parent


def ensure_state_dir(path):
    missing = []
    current = path
    while not os.path.lexists(current):
        missing.append(current)
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    try:
        if not missing:
            if not os.path.isdir(path):
                raise ConfigError("state dir is not a directory: " + path)
            if os.stat(path).st_mode & 0o077:
                raise ConfigError("state dir has group or other permissions, run: chmod 700 " + path)
            return
        for created in reversed(missing):
            os.mkdir(created, 0o700)
            os.chmod(created, 0o700)
    except OSError as exc:
        raise ConfigError("cannot prepare state dir " + path + ": " + exc.strerror)


def require_fts5():
    try:
        idx.check_fts5()
    except idx.IndexError_:
        err("kb-learn: SQLite FTS5 is not available (interpreter %s, sqlite %s)"
            % (sys.executable, sqlite3.sqlite_version))
        sys.exit(2)


def open_index(state):
    try:
        conn = idx.open_existing(state)
    except (idx.IndexError_, sqlite3.Error) as exc:
        err("kb-learn: " + one_line(exc))
        sys.exit(2)
    if conn is None:
        err("kb-learn: no index yet: run 'kb-learn index'")
        sys.exit(2)
    return conn


def cmd_index(args, cfg, state):
    ensure_state_dir(state)
    reader = importlib.import_module("readers." + cfg["harness"])
    try:
        stored = idx.stored_schema_version(state)
        if stored is not None and stored != idx.SCHEMA_VERSION and not args.full:
            err("kb-learn: index schema changed (%s to %s): rebuilding from all transcripts"
                % (one_line(stored), idx.SCHEMA_VERSION))
        conn = idx.open_for_index(state, full=args.full)
        run = idx.index(conn, reader, cfg["transcripts_root"], full=args.full)
        counts = idx.totals(conn)
        bad = idx.unreadable_paths(conn)
        conn.close()
    except (sqlite3.Error, OSError) as exc:
        if not args.full and type(exc) is sqlite3.DatabaseError:
            err("kb-learn: index is corrupt or unreadable: run 'kb-learn index --full'")
            return 2
        err("kb-learn: index failed: " + one_line(exc))
        return 2
    for key in ("files", "sessions", "turns", "skipped_records", "unreadable",
                "malformed_lines", "oversized_lines"):
        print("%s: %d" % (key, counts[key]))
    for key in ("reindexed", "unchanged", "removed"):
        print("files_%s: %d" % (key, run[key]))
    if bad:
        err("unreadable transcripts:")
        for path in bad:
            err("  " + one_line(path))
        return 2
    return 0


def fts_query(text):
    terms = []
    for match in re.finditer(r'"([^"]*)"|(\S+)', text):
        term = match.group(1) if match.group(1) is not None else match.group(2)
        if not re.search(r"\w", term):
            continue
        terms.append('"' + term.replace('"', '""') + '"')
    return " ".join(terms)


def cmd_search(args, cfg, state):
    query = fts_query(args.query)
    if not query:
        err("search needs at least one word")
        return 1
    conn = open_index(state)
    sql = (
        "SELECT t.session_id, t.ts, t.project, t.idx, t.role, t.origin,"
        " snippet(turns_fts, -1, '[', ']', '...', 32)"
        " FROM turns_fts JOIN turns t ON t.rowid = turns_fts.rowid"
        " WHERE turns_fts MATCH ?"
    )
    params = [query]
    if args.project:
        sql += " AND instr(t.project, ?) > 0"
        params.append(args.project)
    if args.since:
        sql += " AND t.ts >= ?"
        params.append(args.since)
    if args.role:
        sql += " AND t.role = ?"
        params.append(args.role)
    if not args.include_machine:
        sql += " AND (t.role = 'assistant' OR t.origin = 'human')"
    sql += " ORDER BY bm25(turns_fts) LIMIT ?"
    params.append(args.limit)
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.DatabaseError as exc:
        err("kb-learn: search failed: " + one_line(exc))
        return 2
    finally:
        conn.close()
    if not rows:
        err("No results")
        if args.json:
            print("[]")
        return 0
    hits = []
    for session_id, ts, project, turn_idx, role, origin, snippet in rows:
        hits.append({
            "session_id": one_line(session_id), "ts": one_line(ts), "project": one_line(project),
            "idx": turn_idx, "role": one_line(role), "origin": one_line(origin),
            "snippet": one_line(snippet)[:SNIPPET_MAX],
        })
    if args.json:
        print(json.dumps(hits, ensure_ascii=False))
        return 0
    for h in hits:
        label = h["role"] + (" (machine)" if h["role"] == "user" and h["origin"] == "machine" else "")
        print("%s  %s  %s  #%d  %s" % (h["session_id"][:8], h["ts"], h["project"], h["idx"], label))
        print("    " + h["snippet"])
    return 0


def cmd_show(args, cfg, state):
    conn = open_index(state)
    try:
        return show_session(args, conn)
    finally:
        conn.close()


def show_session(args, conn):
    prefix = args.session
    ids = [r[0] for r in conn.execute(
        "SELECT DISTINCT session_id FROM turns WHERE substr(session_id, 1, ?) = ? ORDER BY session_id",
        (len(prefix), prefix))]
    if not ids:
        err("no session")
        return 1
    if len(ids) > 1:
        err("ambiguous session prefix, matches:")
        for sid in ids[:10]:
            err("  " + one_line(sid))
        return 1
    session_id = ids[0]
    multiple_files = conn.execute(
        "SELECT COUNT(DISTINCT path) FROM turns WHERE session_id = ?", (session_id,)).fetchone()[0] > 1
    sql = "SELECT path, idx, role, origin, ts, tools, text FROM turns WHERE session_id = ?"
    params = [session_id]
    if args.turn is not None:
        sql += " AND idx BETWEEN ? AND ?"
        params += [args.turn - args.context, args.turn + args.context]
    current_path = None
    for path, turn_idx, role, origin, ts, tools, text in conn.execute(sql + " ORDER BY path, idx", params):
        if multiple_files and path != current_path:
            print("== " + one_line(path))
            current_path = path
        header = "#%d %s %s" % (turn_idx, one_line(role), one_line(ts))
        if role == "user" and origin == "machine":
            header += " [machine]"
        if tools:
            header += " [tools: %s]" % one_line(tools)
        print(header)
        print(safe(text))
        print()
    return 0


def status_line(state):
    """At most two lines for the session-start hook: proposals waiting, then a token notice.

    Each part prints nothing and is skipped on any problem; the exit code is always 0. Every line is fixed text
    and numbers, run through one_line so no control character gets out.
    """
    try:
        pending = review.count_pending(state)
        try:
            # A dropped proposal is filtered from the default list, so it is not "waiting".
            pending -= decide.count_filtered(state)
        except Exception:
            pass
        if pending > 0:
            print(one_line("kb-learn: %d proposals waiting (kb-learn review list)" % pending))
    except Exception:
        pass
    try:
        line = tokenmeta.notice_line(tokenmeta.compute(run.clock()))
        if line:
            print(one_line(line))
    except Exception:
        pass
    return 0


def token_check(state, send):
    """The offline token check. Never raises and never prints: a problem here must not block a run."""
    try:
        tokenmeta.check(state, run.clock(), run.RunLog(state, False), send)
    except Exception:
        pass


def cmd_run(args, cfg, state):
    code = run.refuse_in_child(args.if_due)
    if code is not None:
        return code
    if args.max_sessions is not None:
        low, high = run.RUN_LIMITS["run_max_sessions"][1:]
        if not low <= args.max_sessions <= high:
            err("kb-learn: --max-sessions must be from %d to %d" % (low, high))
            return 1
        cfg = dict(cfg, run_max_sessions=args.max_sessions)
    try:
        if args.dry_run:
            return run.dry_run(args, cfg, state)
        ensure_state_dir(state)
        # Before the due guard, so the notice does not wait for the interval. It writes only when it notifies.
        token_check(state, True)
        reader = importlib.import_module("readers." + cfg["harness"])
        return run.execute(args, cfg, state, reader)
    except review.ReviewError as exc:
        err("kb-learn: " + one_line(exc))
        return 2
    except (OSError, sqlite3.Error, ValueError) as exc:
        detail = exc.strerror if isinstance(exc, OSError) and exc.strerror else type(exc).__name__
        err("kb-learn: run failed (%s)" % one_line(detail))
        return 2


def cmd_status(args, cfg, state):
    print("state_dir: " + one_line(state))
    try:
        reviewed = review.load_reviewed(state)
    except review.ReviewError as exc:
        err("kb-learn: " + one_line(exc))
        return 2
    skipped = sum(1 for entry in reviewed.values() if isinstance(entry, dict) and entry.get("skipped"))
    try:
        accepted = len(review.load_decisions(state))
        rejected = len(review.load_rejected(state))
    except review.ReviewError as exc:
        err("kb-learn: " + one_line(exc))
        return 2
    print("proposals_pending: %d" % review.count_pending(state))
    judged, unjudged, filtered = decide.count_judgments(state)
    print("proposals_judged: %d" % judged)
    print("proposals_unjudged: %d" % unjudged)
    print("proposals_filtered: %d" % filtered)
    judgments_problem = decide.read_judgments(state, True)[1]
    if judgments_problem is not None:
        print("judgments: unreadable (%s)" % one_line(judgments_problem))
    print("proposals_accepted: %d" % accepted)
    print("proposals_rejected: %d" % rejected)
    print("sessions_reviewed: %d" % (len(reviewed) - skipped))
    print("sessions_skipped: %d" % skipped)
    try:
        for line in run.status_lines(state, cfg, reviewed):
            print(line)
    except review.ReviewError as exc:
        err("kb-learn: " + one_line(exc))
        return 2
    try:
        for line in tokenmeta.status_lines(tokenmeta.compute(run.clock())):
            print(line)
    except review.ReviewError as exc:
        print("token: unreadable meta (%s)" % one_line(exc))
    try:
        conn = idx.open_existing(state)
    except (idx.IndexError_, sqlite3.Error) as exc:
        err("kb-learn: " + one_line(exc))
        return 2
    if conn is None:
        print("index: none yet (run 'kb-learn index')")
        return 0
    counts = idx.totals(conn)
    print("last_index_time: " + one_line(idx.last_index_time(conn)))
    for key in ("files", "sessions", "turns", "user_human", "user_machine", "user_unmarked", "unreadable"):
        print("%s: %d" % (key, counts[key]))
    print("db_size_bytes: %d" % os.path.getsize(idx.db_path(state)))
    for path in idx.unreadable_paths(conn):
        print("unreadable_path: " + one_line(path))
    conn.close()
    return 0


def cmd_propose(args, cfg, state):
    if review.CHILD_ENV in os.environ:
        err("kb-learn: refusing to propose inside a reviewer child (%s is set)" % review.CHILD_ENV)
        return 2
    ensure_state_dir(state)
    conn = open_index(state)
    try:
        session_id, problem = review.resolve_session(conn, args.session)
        if problem:
            err(problem)
            return 1
        model = args.model or cfg["model"]
        if cfg["judge_enabled"] and judge.model_family(model) == judge.model_family(cfg["judge_model"]):
            err("kb-learn: --model %s is the same model family as judge_model %s: the judge reviews the reviewer "
                "with another model. Pick another model or set judge_model" % (one_line(model), one_line(cfg["judge_model"])))
            return 2
        result = review.review_session(
            conn, state, session_id, cfg, model, review.default_runner, review.kb_root(),
            force=args.force, dry_run=args.dry_run)
    except review.ReviewError as exc:
        err("kb-learn: " + one_line(exc))
        return 2
    except (OSError, sqlite3.Error, ValueError) as exc:
        # ValueError covers UnicodeError. The text of these errors can hold model text, so print the kind only.
        detail = exc.strerror if isinstance(exc, OSError) and exc.strerror else type(exc).__name__
        err("kb-learn: propose failed, nothing was recorded (%s)" % one_line(detail))
        return 2
    finally:
        conn.close()
    if result.get("no_private_patterns"):
        err("kb-learn: warning: private leak patterns file not found; every proposal is flagged and private")
    if result["status"] == "dry_run":
        sys.stdout.write(result.pop("input"))
        err("input_chars: %d, turns: %d, omitted_turns: %d" % (
            result["input_chars"], result["turns"], result["omitted_turns"]))
        return 0
    if args.json:
        print(json.dumps(result))
        return 0
    print("session: " + one_line(result["session_id"]))
    print("status: " + result["status"])
    for key in ("human_turns", "proposals", "dropped", "rejected_before", "leak_flagged"):
        print("%s: %d" % (key, result[key]))
    return 0


def judge_selection(args, state, cfg):
    """The valid staged proposals to judge. Raises decide.UsageError (exit 1) or a ReviewError (exit 2)."""
    if args.ids and (args.unjudged or args.all) or (args.unjudged and args.all):
        raise decide.UsageError("give ids, --unjudged or --all, not a mix")
    if not review_state(state, False):
        return []
    if args.ids:
        picked, seen = [], set()
        for proposal_id in args.ids:
            if proposal_id not in seen:
                seen.add(proposal_id)
                picked.append(decide.find_staged(state, proposal_id))
        return picked
    items = decide.scan_staged(state)
    bad = [s for s in items if s.problem is not None]
    if bad:
        raise decide.Refusal("staged file %s is invalid (%s): fix or delete it by hand"
                             % (one_line(bad[0].id or bad[0].folder), one_line(bad[0].problem)))
    # Two sessions that share the first 8 characters share one judgments key: a batch never judges them.
    ambiguous = decide.ambiguous_ids(items)
    for shared in sorted(ambiguous):
        err("kb-learn: skipping %s: two sessions share this id" % one_line(shared))
    items = [s for s in items if s.id not in ambiguous]
    if args.all:
        return items
    judgments = judge.load_judgments(state)
    return [s for s in items if judge.needs_judging(judgments, s.id, s.record["created_at"], cfg["judge_max_attempts"])]


def cmd_judge(args, cfg, state):
    if review.CHILD_ENV in os.environ:
        err("kb-learn: refusing to judge inside a reviewer child (%s is set)" % review.CHILD_ENV)
        return 2
    if not cfg["judge_enabled"]:
        err("kb-learn: the judge is off (judge_enabled is false in the config)")
        return 2
    try:
        picked = judge_selection(args, state, cfg)
        cap = cfg["judge_max_usd_per_call"]
        worst = round(len(picked) * cap, 2)
        limit = args.max_usd if args.max_usd is not None else cfg["run_max_usd"]
        # A batch has no other spend cap: a named list of ids is the person's own choice and is not capped here.
        over = not args.ids and worst > limit + 1e-9
        if args.dry_run:
            corpus = judge.load_corpus(review.kb_root()) if picked else []
            ctx = judge.make_context(cfg, corpus)
            for staged in picked:
                related = len(judge.prepare(staged.record, ctx).slugs)
                print("would judge %s (model %s, %d related entries)" % (staged.id, cfg["judge_model"], related))
            print("worst_case_spend: %d calls, USD %.2f (cap USD %g per call)" % (len(picked), worst, cap))
            if over:
                print("needs --max-usd %.2f (limit USD %.2f)" % (worst, limit))
            return 0
        if over:
            raise decide.UsageError("worst-case spend USD %.2f is over the limit USD %.2f (run_max_usd, or --max-usd): "
                                    "nothing was judged. Add --max-usd %.2f to allow it, or judge fewer proposals"
                                    % (worst, limit, math.ceil(worst * 100) / 100))
        if not picked:
            print("nothing to judge")
            return 0
        review.read_token()
        with review.review_lock(state):
            ctx = judge.make_context(cfg, judge.load_corpus(review.kb_root()), review.make_leak_scanner())
            calls = 0
            for staged in picked:
                try:
                    calls += 1
                    record, judged = judge.judge_and_record_outcome(state, staged, ctx, review.default_runner)
                except review.AuthError:
                    err("kb-learn: " + review.AUTH_MESSAGE)
                    print("spend: %d calls, worst case USD %.2f" % (calls, calls * cap))
                    return 2
                except judge.JudgeFailure as exc:
                    # Refused before any call (kind model): no attempt counts and nothing is spent.
                    calls -= 1
                    print("%s  refused  -  -  (%s)" % (staged.id, one_line(exc)))
                    continue
                if not judged:
                    kept = "" if record["verdict"] == judge.UNJUDGED else ", the earlier judgment stays"
                    print("%s  unjudged  -  -  (attempt %d of %d%s)" % (staged.id, record["attempts"], cfg["judge_max_attempts"], kept))
                else:
                    print("%s  %s  %s  %s" % (staged.id, record["verdict"], record["reason"], record["confidence"]))
            print("spend: %d calls, worst case USD %.2f" % (calls, calls * cap))
        return 0
    except decide.UsageError as exc:
        err("kb-learn: " + one_line(exc))
        return 1
    except review.ReviewError as exc:
        err("kb-learn: " + one_line(exc))
        return 2
    except (OSError, sqlite3.Error, ValueError) as exc:
        detail = exc.strerror if isinstance(exc, OSError) and exc.strerror else type(exc).__name__
        err("kb-learn: judge failed (%s)" % one_line(detail))
        return 2


def review_state(state, must_exist):
    """False when there is no state dir (nothing staged). An existing one must be private (mode 700)."""
    if not os.path.isdir(state):
        if must_exist:
            raise decide.UsageError("no pending proposals")
        return False
    ensure_state_dir(state)
    return True


def cmd_review_list(args, state):
    items, problems = decide.list_proposals(state) if review_state(state, False) else ([], [])
    for label, reason in problems:
        if label == decide.JUDGMENTS_LABEL:
            err("kb-learn: %s is unreadable (%s): every proposal shows as unjudged" % (one_line(label), one_line(reason)))
        else:
            err("kb-learn: invalid staged file %s (%s)" % (one_line(label), one_line(reason)))
    dropped = [item for item in items if item["verdict"] == "drop"]
    visible = [item for item in items if item["verdict"] != "drop"]
    if getattr(args, "filtered", False):
        shown = dropped
    else:
        shown = visible
    if getattr(args, "json", False):
        print(json.dumps({"items": shown, "filtered": len(dropped)}, ensure_ascii=False))
    elif getattr(args, "filtered", False):
        if not dropped:
            print("no filtered proposals")
        for item in dropped:
            print(decide.format_filtered_line(item))
    else:
        if not items:
            print("no proposals")
        for item in visible:
            print(decide.format_summary_line(item))
        if dropped:
            print("%d filtered (review list --filtered)" % len(dropped))
    return 2 if problems else 0


def cmd_review_show(args, state):
    review_state(state, True)
    staged = decide.find_staged(state, args.id)
    print(decide.format_show(staged, decide.judgment_lines(state, staged)))
    return 0


def cmd_review_accept(args, state):
    review_state(state, True)
    for line in decide.accept(state, review.kb_root(), args.id, args.store, args.revision):
        print(line)
    return 0


def cmd_review_reject(args, state):
    review_state(state, True)
    for line in decide.reject(state, args.id, args.reason):
        print(line)
    return 0


def cmd_review_rejected(args, state):
    records = review.load_rejected(state) if review_state(state, False) else []
    if not records:
        print("no rejected proposals")
    for record in records:
        print(decide.format_rejected_line(record))
    return 0


def cmd_review_forget(args, state):
    if not review_state(state, False):
        raise decide.UsageError("no rejected record with id: " + one_line(args.id)[:40])
    for line in decide.forget(state, args.id, args.time):
        print(line)
    return 0


REVIEW_COMMANDS = {"list": cmd_review_list, "show": cmd_review_show, "accept": cmd_review_accept,
                   "reject": cmd_review_reject, "rejected": cmd_review_rejected, "forget": cmd_review_forget}


def cmd_review(args, cfg, state):
    try:
        return REVIEW_COMMANDS[args.review_command or "list"](args, state)
    except decide.UsageError as exc:
        err("kb-learn: " + one_line(exc))
        return 1
    except review.ReviewError as exc:
        err("kb-learn: " + one_line(exc))
        return 2
    except (OSError, sqlite3.Error, ValueError) as exc:
        detail = exc.strerror if isinstance(exc, OSError) and exc.strerror else type(exc).__name__
        err("kb-learn: review failed (%s)" % one_line(detail))
        return 2


def cmd_token(args):
    """token set, adopt, status and check. None of them needs the config, the index or FTS5."""
    try:
        return _token_command(args)
    except review.ReviewError as exc:
        err("kb-learn: " + one_line(exc))
        return 2
    except OSError as exc:
        err("kb-learn: token command failed (%s)" % one_line(exc.strerror or type(exc).__name__))
        return 2
    except (ConfigError, notify.ConfigError) as exc:
        err("kb-learn: " + one_line(exc))
        return 2


def _token_command(args):
    now_ts = run.clock()
    if args.token_command == "set":
        meta = tokenmeta.set_token(sys.stdin, now_ts)
        expires = tokenmeta.fmt_time(tokenmeta.parse_time(meta["created"]) + meta["lifetime_days"] * tokenmeta.DAY)
        print("token saved; expires " + expires)
        return 0
    if args.token_command == "adopt":
        meta = tokenmeta.adopt(args.force)
        expires = tokenmeta.fmt_time(tokenmeta.parse_time(meta["created"]) + meta["lifetime_days"] * tokenmeta.DAY)
        print("token meta written from the token file's time; expires " + expires)
        return 0
    if args.token_command == "status":
        info = tokenmeta.compute(now_ts)
        if args.json:
            print(json.dumps(info, sort_keys=True))
            return 0
        for line in tokenmeta.status_lines(info):
            print(line)
        return 0
    # check
    state = state_dir_path()
    send = args.notify
    if send:
        check_state_dir(state)
        ensure_state_dir(state)
    info = tokenmeta.compute(now_ts)
    if send:
        tokenmeta.notify_if_due(state, info, run.RunLog(state, False))
    line = tokenmeta.notice_line(info)
    if line:
        print(one_line(line))
    return 0


def state_dir_lines():
    """The dirs the scheduled job uses (the defaults, no variable) and the ones this shell resolves, with a warning
    when they differ: KB_LEARN_STATE, XDG_STATE_HOME and AGENT_EVALS_CONFIG_DIR steer manual commands only."""
    job_state = state_dir_path({})
    shell_state = state_dir_path()
    job_config = os.path.realpath(os.path.expanduser("~/.config/agent-evals"))
    shell_config = os.path.realpath(review._config_dir())
    lines = ["state_dir_job: " + one_line(job_state), "state_dir_shell: " + one_line(shell_state),
             "token_dir_job: " + one_line(job_config), "token_dir_shell: " + one_line(shell_config)]
    if job_state != shell_state or job_config != shell_config:
        lines.append("warning: this shell resolves other dirs than the scheduled job and the session-start poke use "
                     "(KB_LEARN_STATE, XDG_STATE_HOME and AGENT_EVALS_CONFIG_DIR apply to manual commands only); "
                     "'kb-learn status' here does not show what the job did")
    return lines


def schedule_extra_lines():
    """Last run, next due and token state for schedule status. Each part reports a problem and never raises."""
    lines = []
    lines += state_dir_lines()
    try:
        state = state_dir_path()
        cfg = load_config()
        wanted = ("last_run:", "next_due:", "consecutive_failures:", "auth_failed:")
        lines += [line for line in run.status_lines(state, cfg, review.load_reviewed(state)) if line.startswith(wanted)]
    except (ConfigError, review.ReviewError, OSError, ValueError) as exc:
        lines.append("run_state: unavailable (%s)" % one_line(exc))
    try:
        lines += tokenmeta.status_lines(tokenmeta.compute(run.clock()))
    except (review.ReviewError, OSError, ValueError) as exc:
        lines.append("token: unreadable meta (%s)" % one_line(exc))
    return lines


def cmd_schedule(args):
    """schedule install, uninstall and status. None of them needs the index or FTS5."""
    try:
        if args.schedule_command == "status":
            return schedule.status(schedule_extra_lines)
        if args.schedule_command == "install":
            return schedule.install(args.dry_run)
        return schedule.uninstall(args.dry_run)
    except (ConfigError, notify.ConfigError) as exc:
        err("kb-learn: " + one_line(exc))
        return 2
    except OSError as exc:
        err("kb-learn: schedule failed (%s)" % one_line(exc.strerror or type(exc).__name__))
        return 2


def cmd_notify_setup(args):
    """notify setup: the webhook id and files (a human at a terminal), or --desktop-only (no id, no files, no terminal)."""
    try:
        if args.desktop_only:
            if args.base_url is not None or args.machine is not None or args.file is not None or args.rotate:
                raise notify.ConfigError("--desktop-only cannot be combined with --base-url, --machine, --file or --rotate")
            return notify_setup.desktop_only()
        if args.base_url is None:
            raise notify.ConfigError("notify setup needs --base-url URL, or --desktop-only")
        return notify_setup.setup(args.base_url, args.machine, args.file, args.rotate)
    except decide.UsageError as exc:
        err("kb-learn: " + one_line(exc))
        return 1
    except notify.ConfigError as exc:
        err("kb-learn: " + one_line(exc))
        return 2
    except OSError as exc:
        err("kb-learn: notify setup failed (%s)" % one_line(exc.strerror or type(exc).__name__))
        return 2


def cmd_notify(args):
    """notify test: one fixed message on every channel. A bad notify.json exits 2 before anything is sent."""
    if args.notify_command == "setup":
        return cmd_notify_setup(args)
    try:
        notify.load_config()
    except notify.ConfigError as exc:
        err("kb-learn: " + one_line(exc))
        return 2
    results = notify.send(notify.EVENT_TEST, notify.MSG_TEST)
    for name in notify.CHANNELS:
        print("%s: %s" % (name, results[name]))
    return 2 if "failed" in results.values() else 0


def positive_int(value):
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a positive integer")
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def non_negative_int(value):
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a non-negative integer")
    if number < 0:
        raise argparse.ArgumentTypeError("must be a non-negative integer")
    return number


def positive_usd(value):
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a positive number of USD")
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be a positive number of USD")
    return number


def model_name(value):
    if not review.MODEL_RE.fullmatch(value):
        raise argparse.ArgumentTypeError("must match [a-z0-9][a-z0-9._-]*")
    return value


def iso_date(value):
    try:
        datetime.datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError("must be YYYY-MM-DD")
    return value


class UsageParser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        err("kb-learn: " + message)
        sys.exit(1)


def build_parser():
    parser = UsageParser(prog="kb-learn", description="Search past agent session transcripts.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("index", help="build or update the index")
    p.add_argument("--full", action="store_true", help="drop and rebuild everything")
    p = sub.add_parser("search", help="full-text search")
    p.add_argument("query")
    p.add_argument("--project")
    p.add_argument("--since", type=iso_date)
    p.add_argument("--role", choices=("user", "assistant"))
    p.add_argument("--include-machine", action="store_true",
                   help="also search user turns the person did not type (reports, notifications)")
    p.add_argument("--limit", type=positive_int, default=10)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("show", help="print the turns of a session")
    p.add_argument("session")
    p.add_argument("--turn", type=non_negative_int)
    p.add_argument("--context", type=non_negative_int, default=2)
    p = sub.add_parser("propose", help="review one session with a model and stage KB entry proposals")
    p.add_argument("session")
    p.add_argument("--model", type=model_name)
    p.add_argument("--dry-run", action="store_true", help="print the user message (transcript text, not the system prompt), call nothing")
    p.add_argument("--force", action="store_true", help="review again a session already reviewed")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("judge", help="have the judge model annotate staged proposals (it never accepts or rejects)")
    p.add_argument("ids", nargs="*", metavar="ID", help="staged proposal ids; none means --unjudged")
    p.add_argument("--unjudged", action="store_true", help="proposals with no judgment, or a failed one with attempts left")
    p.add_argument("--all", action="store_true", help="every staged proposal, judged again")
    p.add_argument("--dry-run", action="store_true", help="list what would be judged and the worst-case spend; call nothing")
    p.add_argument("--max-usd", type=positive_usd, metavar="N",
                   help="allow --all or --unjudged a worst-case spend of N USD (default: run_max_usd)")
    p = sub.add_parser("review", help="list, read, accept or reject staged proposals (default: list)")
    p.add_argument("--json", action="store_true")
    review_sub = p.add_subparsers(dest="review_command")
    q = review_sub.add_parser("list", help="pending proposals (the judge's drops are hidden)")
    q.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    q.add_argument("--filtered", action="store_true", help="only the proposals the judge dropped, with reason and ref")
    q = review_sub.add_parser("show", help="print one proposal")
    q.add_argument("id")
    q = review_sub.add_parser("accept", help="write a proposal into the KB (the only write path)")
    q.add_argument("id")
    q.add_argument("--store", choices=review.STORES)
    q.add_argument("--revision", action="store_true", help="write the judge's stored revision text instead of the proposal's")
    q = review_sub.add_parser("reject", help="drop a proposal and remember it")
    q.add_argument("id")
    q.add_argument("--reason", default="")
    review_sub.add_parser("rejected", help="rejected proposals that propose still drops")
    q = review_sub.add_parser("forget", help="remove one rejected record so propose can bring the idea back")
    q.add_argument("id")
    q.add_argument("--time", help="the record time, when two records share the id")
    p = sub.add_parser("run", help="index, then review the oldest quiet unreviewed sessions (unattended engine)")
    p.add_argument("--if-due", action="store_true", help="exit 0 quietly unless the interval and backoff allow a run")
    p.add_argument("--max-sessions", type=positive_int, help="at most N sessions this run (1 to 50)")
    p.add_argument("--dry-run", action="store_true", help="list what would be reviewed and why not; change nothing")
    p.add_argument("--json", action="store_true")
    p.add_argument("--verbose", action="store_true", help="log lines also go to stderr")
    p = sub.add_parser("status", help="index, review and run status")
    p.add_argument("--line", action="store_true",
                   help="proposals waiting and a token notice, one line each, else nothing (session-start hook)")
    p = sub.add_parser("token", help="the reviewer token's expiry record")
    token_sub = p.add_subparsers(dest="token_command", required=True)
    token_sub.add_parser("set", help="read a new token from stdin, write the token file and its expiry record")
    q = token_sub.add_parser("adopt", help="write the expiry record from the existing token file's time")
    q.add_argument("--force", action="store_true", help="replace an existing record")
    q = token_sub.add_parser("status", help="state, days left, created and expiry")
    q.add_argument("--json", action="store_true")
    q = token_sub.add_parser("check", help="offline check for schedulers and hooks; prints the notice when one is due")
    q.add_argument("--notify", action="store_true", help="also send a notification once per threshold (30, 7, 1 days, expired)")
    p = sub.add_parser("schedule", help="the unattended job (launchd agent or systemd user timer) that runs 'run --if-due'")
    schedule_sub = p.add_subparsers(dest="schedule_command", required=True)
    for name, text in (("install", "write the job files and load them; only files carrying the agent-home marker are replaced"),
                       ("uninstall", "unload the job and remove the files that carry the agent-home marker")):
        q = schedule_sub.add_parser(name, help=text)
        q.add_argument("--dry-run", action="store_true", help="print the files and commands; write and call nothing")
    schedule_sub.add_parser("status", help="installed, loaded, last run, next due and token state")
    p = sub.add_parser("notify", help="notification channels")
    notify_sub = p.add_subparsers(dest="notify_command", required=True)
    notify_sub.add_parser("test", help="send one fixed test message on every configured channel")
    q = notify_sub.add_parser("setup", help="make the Home Assistant webhook (a human at a terminal), or check the desktop channels")
    q.add_argument("--base-url", help="Home Assistant base URL: http or https, host, optional port, no path")
    q.add_argument("--machine", help="machine name in the webhook id (default: the short host name)")
    q.add_argument("--file", help="webhook file (default ~/.config/agent-home/ha-webhook)")
    q.add_argument("--rotate", action="store_true", help="replace an existing webhook file and notify.json")
    q.add_argument("--desktop-only", action="store_true",
                   help="desktop notifications only: no id, no files; tests the desktop channels and needs no terminal")
    return parser


COMMANDS = {"index": cmd_index, "search": cmd_search, "show": cmd_show, "propose": cmd_propose,
            "status": cmd_status, "review": cmd_review, "run": cmd_run, "judge": cmd_judge}


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "status" and args.line:
        try:
            return status_line(state_dir_path())
        except Exception:
            return 0
    if args.command == "token":
        return cmd_token(args)
    if args.command == "notify":
        return cmd_notify(args)
    if args.command == "schedule":
        return cmd_schedule(args)
    try:
        cfg = load_config()
        state = state_dir_path()
        check_state_dir(state)
    except ConfigError as exc:
        err("kb-learn: " + one_line(exc))
        if args.command == "status":
            print("config: invalid (%s)" % one_line(exc))
        return 2
    require_fts5()
    try:
        return COMMANDS[args.command](args, cfg, state)
    except (ConfigError, notify.ConfigError) as exc:
        err("kb-learn: " + one_line(exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())
