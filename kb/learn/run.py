"""Unattended reviewer run: index, then review the oldest quiet unreviewed sessions within hard limits.

Built to be poked often and from a detached process (hook, launchd, systemd timer). It only stages
proposals through the same code path as `propose`; it never accepts anything. Nothing it prints or logs
holds transcript text, model text or the token.
"""
from __future__ import annotations

import datetime
import fcntl
import json
import os
import re
import secrets
import signal
import sqlite3
import sys
import time

import decide
import index as idx
import judge
import notify
import review

STATE_NAME = "run-state.json"
LOG_NAME = "run.log"
LOCK_NAME = ".run.lock"
LOG_ROTATE_BYTES = 200 * 1024
MAX_SESSION_FAILURES = 3
BACKOFF_CAP_SECONDS = 24 * 3600
# A last_run_started further ahead than this is a wrong clock, not a schedule.
CLOCK_SKEW_SLACK_SECONDS = 3600
# Runner failures in a row (different sessions) that end a run: one is a session problem, two look like an outage.
MAX_RUNNER_FAILURES_IN_A_ROW = 2

# key: (default, low, high). run_max_usd is a float, the others are integers.
RUN_LIMITS = {
    "run_interval_hours": (6, 1, 168),
    "run_quiet_minutes": (30, 0, 1440),
    "run_max_sessions": (5, 1, 50),
    "run_max_minutes": (10, 1, 60),
    "run_max_usd": (2.5, 0.5, 20),
}

STATE_KEYS = ("last_run_started", "last_run_finished", "last_run_result", "consecutive_failures",
              "sessions", "auth_failed")
SESSION_KEYS = ("count", "reason", "failed_permanently")
AUTH_KEYS = ("token_mtime_ns", "at")


class RunError(review.ReviewError):
    """The message is safe to print."""


class RunInterrupted(BaseException):
    """SIGTERM or SIGHUP during a run. A BaseException so no handler for a review error swallows it."""

    def __init__(self, signum):
        BaseException.__init__(self, signum)
        self.signum = signum


def clock():
    """Epoch seconds. KB_LEARN_NOW (YYYY-MM-DDTHH:MM:SSZ) replaces the clock only when KB_LEARN_TEST=1: tests only."""
    fake = os.environ.get("KB_LEARN_NOW")
    if fake and os.environ.get("KB_LEARN_TEST") == "1":
        try:
            parsed = datetime.datetime.strptime(fake, "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            raise RunError("KB_LEARN_NOW must be YYYY-MM-DDTHH:MM:SSZ")
        return parsed.replace(tzinfo=datetime.timezone.utc).timestamp()
    return time.time()


def iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text):
    return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc).timestamp()


def one_line(value, limit=200):
    return re.sub(r"\s+", " ", str(value)).strip()[:limit]


def err(message):
    sys.stderr.write(message + "\n")


def refuse_in_child(if_due):
    """The reviewer child gets KB_LEARN_CHILD: a hook inside it must never start a run. Returns an exit code or None."""
    if review.CHILD_ENV not in os.environ:
        return None
    if if_due:
        return 0
    err("kb-learn: refusing to run inside a reviewer child (%s is set)" % review.CHILD_ENV)
    return 2


# ---------------------------------------------------------------- run state

def blank_state():
    return {"last_run_started": "", "last_run_finished": "", "last_run_result": "", "consecutive_failures": 0,
            "sessions": {}, "auth_failed": None}


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_time(value):
    if not isinstance(value, str):
        return False
    if value == "":
        return True
    try:
        parse_iso(value)
    except ValueError:
        return False
    return True


def _valid_state(data):
    if not isinstance(data, dict) or set(data) != set(STATE_KEYS):
        return False
    if not (_is_time(data["last_run_started"]) and _is_time(data["last_run_finished"])
            and isinstance(data["last_run_result"], str) and _is_int(data["consecutive_failures"])):
        return False
    sessions = data["sessions"]
    if not isinstance(sessions, dict):
        return False
    for sid, entry in sessions.items():
        if not review.SESSION_DIR_RE.fullmatch(sid) or ".." in sid:
            return False
        if not (isinstance(entry, dict) and set(entry) == set(SESSION_KEYS) and _is_int(entry["count"])
                and isinstance(entry["reason"], str) and isinstance(entry["failed_permanently"], bool)):
            return False
    auth = data["auth_failed"]
    if auth is not None:
        if not (isinstance(auth, dict) and set(auth) == set(AUTH_KEYS) and _is_int(auth["token_mtime_ns"])
                and _is_time(auth["at"])):
            return False
    return True


def state_path(state):
    return os.path.join(state, STATE_NAME)


def load_run_state(state):
    path = state_path(state)
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except FileNotFoundError:
        return blank_state()
    except OSError:
        raise RunError("%s unreadable: %s" % (STATE_NAME, path))
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=review._pairs, parse_constant=review._no_constant)
    except Exception:
        raise RunError("%s is not valid JSON: %s" % (STATE_NAME, path))
    if not _valid_state(data):
        raise RunError("%s has an unexpected shape: %s" % (STATE_NAME, path))
    return data


def save_run_state(state, data):
    tmp = os.path.join(state, ".run-state-%s.tmp" % secrets.token_hex(6))
    try:
        review._write_file(tmp, json.dumps(data, indent=2, sort_keys=True) + "\n")
        os.replace(tmp, state_path(state))
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)


# ---------------------------------------------------------------- log

class RunLog(object):
    """One line per event: time, event, session prefix, counts. No transcript text, model text or token."""

    def __init__(self, state, verbose):
        self.path = os.path.join(state, LOG_NAME)
        self.verbose = verbose

    @staticmethod
    def _value(value):
        return re.sub(r"[^A-Za-z0-9_.:-]", "_", str(value))[:60]

    def event(self, name, session="", **fields):
        line = "%s %s %s" % (iso(clock()), name, (session or "-")[:8])
        for key in sorted(fields):
            line += " %s=%s" % (key, self._value(fields[key]))
        if self.verbose:
            err(line)
        try:
            try:
                if os.path.getsize(self.path) >= LOG_ROTATE_BYTES:
                    os.replace(self.path, self.path + ".1")
            except FileNotFoundError:
                pass
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.fchmod(fd, 0o600)
                os.write(fd, (line + "\n").encode("ascii", "replace"))
            finally:
                os.close(fd)
        except OSError:
            pass


# ---------------------------------------------------------------- due guard

def token_mtime_ns():
    """The token file's mtime, or None when it is missing. The token itself is never read here."""
    try:
        return os.stat(review.token_path()).st_mtime_ns
    except OSError:
        return None


def decide_due(rs, cfg, now_ts, token_mtime, honour_interval):
    """Returns (due, reason, next_due_ts). reason: ok, interval, backoff, auth-failed, token-replaced, clock-skew."""
    auth = rs["auth_failed"]
    if auth is not None:
        if token_mtime is None or token_mtime == auth["token_mtime_ns"]:
            return False, "auth-failed", None
        return True, "token-replaced", None
    if not honour_interval or not rs["last_run_started"]:
        return True, "ok", None
    interval = cfg["run_interval_hours"] * 3600
    failures = rs["consecutive_failures"]
    wait = interval
    reason = "interval"
    if failures > 0:
        wait = max(interval, min(BACKOFF_CAP_SECONDS, interval * 2 ** min(failures, 20)))
        reason = "backoff"
    last_started = parse_iso(rs["last_run_started"])
    if last_started > now_ts + CLOCK_SKEW_SLACK_SECONDS:
        return True, "clock-skew", None
    next_due = last_started + wait
    if now_ts >= next_due:
        return True, "ok", next_due
    return False, reason, next_due


def take_lock(state):
    """Exclusive non-blocking flock on the run lock. Returns the fd, or None when another run holds it."""
    fd = os.open(os.path.join(state, LOCK_NAME), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise
    return fd


# ---------------------------------------------------------------- candidates

CANDIDATE_SQL = (
    "SELECT t.session_id, MAX(f.mtime_ns) FROM turns t JOIN files f ON f.path = t.path"
    " WHERE f.status = 'ok' GROUP BY t.session_id")


def find_candidates(conn, state, cfg, rs, now_ts):
    """Returns (candidates oldest first, exclusion counts). A skipped session is checked again."""
    reviewed = review.load_reviewed(state)
    counts = {"indexed": 0, "reviewed": 0, "failed_permanently": 0, "too_recent": 0, "few_human_turns": 0,
              "unsafe_id": 0}
    found = []
    for session_id, mtime_ns in conn.execute(CANDIDATE_SQL).fetchall():
        counts["indexed"] += 1
        if not review.SESSION_DIR_RE.fullmatch(session_id) or ".." in session_id:
            counts["unsafe_id"] += 1
            continue
        previous = reviewed.get(session_id)
        if isinstance(previous, dict) and not previous.get("skipped"):
            counts["reviewed"] += 1
            continue
        if rs["sessions"].get(session_id, {}).get("failed_permanently"):
            counts["failed_permanently"] += 1
            continue
        if mtime_ns is None or mtime_ns < 0 or now_ts - mtime_ns / 1e9 < cfg["run_quiet_minutes"] * 60:
            counts["too_recent"] += 1
            continue
        # The same count review_session uses, so a candidate is never skipped there and left to come back each run.
        humans = review.human_turn_count(review.select_turns(conn, session_id))
        if humans < cfg["min_human_turns"]:
            counts["few_human_turns"] += 1
            continue
        found.append({"session_id": session_id, "last_activity": mtime_ns, "human_turns": humans})
    found.sort(key=lambda c: (c["last_activity"], c["session_id"]))
    return found, counts


# ---------------------------------------------------------------- failure bookkeeping

def record_session_failure(rs, session_id, reason):
    entry = rs["sessions"].setdefault(session_id, {"count": 0, "reason": "", "failed_permanently": False})
    entry["count"] += 1
    entry["reason"] = one_line(reason)
    if entry["count"] >= MAX_SESSION_FAILURES:
        entry["failed_permanently"] = True
    return entry


def on_auth_failure(info):
    """Called once when the runner says the token was refused.

    It writes the marker and one log line, then sends one fixed notification (once per marker: a later poke never
    gets here until the token file changes). The marker is saved first, so a failing channel cannot lose it.

    info: state (dir), run_state (the live dict, saved here), token_mtime_ns, session_id, log.
    """
    mtime = info.get("token_mtime_ns")
    info["run_state"]["auth_failed"] = {"token_mtime_ns": mtime if mtime is not None else 0, "at": iso(clock())}
    save_run_state(info["state"], info["run_state"])
    info["log"].event("auth-failed", info.get("session_id", ""))
    try:
        notify.send(notify.EVENT_REJECTED, notify.MSG_REJECTED, info["log"])
    except Exception:
        pass


def failed_permanently_ids(rs, reviewed):
    return sorted(sid for sid, e in rs["sessions"].items()
                  if e["failed_permanently"] and not (isinstance(reviewed.get(sid), dict) and not reviewed[sid].get("skipped")))


# ---------------------------------------------------------------- execute

def max_calls(cfg):
    """Model calls the spend limit allows in one run (worst case, at the per-call cap)."""
    return int(round(cfg["run_max_usd"], 6) // float(review.MAX_BUDGET_USD))


def worst_case_usd(calls, judge_calls=0, judge_cap=0.0):
    return round(calls * float(review.MAX_BUDGET_USD) + judge_calls * judge_cap, 2)


def judge_enabled(cfg):
    return bool(cfg.get("judge_enabled"))


def judge_call_bound(cfg, leftover=0):
    """The judge calls a run may make: one for each proposal the sessions it may review can stage, plus one for each
    proposal that is unjudged now (leftover). The end-of-run pass judges both kinds."""
    sessions = min(cfg["run_max_sessions"], max_calls(cfg))
    return sessions * review.MAX_PROPOSALS + leftover


def worst_case_bound(cfg, leftover=0):
    """The most a run could spend: the sessions it may review (one reviewer call each), plus a judge call at the
    judge cap for every proposal those sessions may stage and for every leftover unjudged proposal (the
    end-of-run pass), never above run_max_usd. A run cannot go past run_max_usd: each call is checked before it starts."""
    sessions = min(cfg["run_max_sessions"], max_calls(cfg))
    total = sessions * float(review.MAX_BUDGET_USD)
    if judge_enabled(cfg):
        total += judge_call_bound(cfg, leftover) * float(cfg["judge_max_usd_per_call"])
    return round(min(cfg["run_max_usd"], total), 2)


def count_leftover(state, cfg):
    """Staged proposals that need a judgment now (the leftover pass would judge them). 0 when state cannot be read."""
    if not os.path.isdir(state):
        return 0
    try:
        items = decide.scan_staged(state)
        ambiguous = decide.ambiguous_ids(items)
        judgments = judge.load_judgments(state, True)
    except (review.ReviewError, OSError):
        return 0
    return sum(1 for s in items if s.record is not None and s.id not in ambiguous
               and judge.needs_judging(judgments, s.id, s.record["created_at"], cfg["judge_max_attempts"]))


def _finish(rs, state, result):
    rs["last_run_finished"] = iso(clock())
    rs["last_run_result"] = result
    save_run_state(state, rs)


def _emit(args, summary):
    if args.json:
        print(json.dumps(summary))
    elif summary["proposals"] > 0 and summary["status"] in ("ok", "time-cap", "spend-cap"):
        print("kb-learn: %d proposals from %d sessions (kb-learn review list)" % (summary["proposals"], summary["sessions"]))


def execute(args, cfg, state, reader):
    """The real run. The state dir exists and is private. Returns the exit code."""
    if args.if_due:
        # Cheap check before the lock so a poke that is not due creates and writes nothing.
        due = decide_due(load_run_state(state), cfg, clock(), token_mtime_ns(), honour_interval=True)[0]
        if not due:
            return 0
    fd = take_lock(state)
    if fd is None:
        if args.if_due:
            return 0
        err("kb-learn: another run is active")
        return 2
    restore = _install_signal_handlers()
    try:
        return _run_locked(args, cfg, state, reader)
    except RunInterrupted as exc:
        _record_interrupted(state)
        return 128 + exc.signum
    finally:
        restore()
        os.close(fd)


def _raise_interrupted(signum, frame):
    raise RunInterrupted(signum)


def _install_signal_handlers():
    """SIGTERM and SIGHUP raise RunInterrupted so the runner's cleanup kills the claude child (it has its own
    session, so a plain death of this process would orphan it). A SIGHUP that was ignored when the run started
    (the session-start poke's trap) stays ignored: the person closing a terminal must not cut a detached run short.
    Returns a function that restores the old handlers."""
    previous = {}
    for signum in (signal.SIGTERM, signal.SIGHUP):
        if signum == signal.SIGHUP and signal.getsignal(signum) == signal.SIG_IGN:
            continue
        try:
            previous[signum] = signal.signal(signum, _raise_interrupted)
        except ValueError:
            # Not the main thread: signals cannot be handled here.
            pass

    def restore():
        for signum, handler in previous.items():
            signal.signal(signum, handler if handler is not None else signal.SIG_DFL)

    return restore


def _record_interrupted(state):
    """The run was cut short: say so in run-state.json, whatever state it was in. Never raises."""
    try:
        rs = load_run_state(state)
        _finish(rs, state, "interrupted")
        RunLog(state, False).event("run-interrupted")
    except (review.ReviewError, OSError):
        pass


def _run_locked(args, cfg, state, reader):
    if_due = args.if_due
    rs = load_run_state(state)
    now_ts = clock()
    log = RunLog(state, args.verbose)
    token_mtime = token_mtime_ns()
    due, reason, _ = decide_due(rs, cfg, now_ts, token_mtime, honour_interval=if_due)
    if reason == "clock-skew":
        log.event("clock-skew")
    if not due:
        if if_due:
            return 0
        err("kb-learn: the last run was refused for its token and the token file is unchanged: replace it")
        return 2
    try:
        review.read_token()
    except review.RunnerError as exc:
        log.event("no-token")
        if if_due:
            return 0
        err("kb-learn: no token (%s)" % one_line(exc))
        return 2
    if rs["auth_failed"] is not None:
        rs["auth_failed"] = None
        log.event("auth-cleared")
    rs["last_run_started"] = iso(now_ts)
    rs["last_run_result"] = "running"
    save_run_state(state, rs)
    log.event("run-start", reason=reason)
    started = clock()
    calls = 0
    judge_calls = 0
    judge_cap = float(cfg["judge_max_usd_per_call"]) if judge_enabled(cfg) else 0.0
    summary = {"status": "ok", "sessions": 0, "proposals": 0, "failed": 0, "calls": 0, "worst_case_usd": 0.0,
               "judge_calls": 0, "judged": 0}

    def spent_usd():
        """Worst-case spend so far: every call counts at its cap, the reviewer's and the judge's."""
        return round(calls * float(review.MAX_BUDGET_USD) + judge_calls * judge_cap, 6)

    def fill_spend():
        summary["calls"], summary["judge_calls"] = calls + judge_calls, judge_calls
        summary["worst_case_usd"] = worst_case_usd(calls, judge_calls, judge_cap)

    def stop_failed(code_reason, detail):
        rs["consecutive_failures"] += 1
        fill_spend()
        _finish(rs, state, "failed")
        log.event("run-failed", reason=code_reason, failures=rs["consecutive_failures"])
        summary["status"] = "failed"
        if args.json:
            print(json.dumps(summary))
        if if_due:
            return 0
        err("kb-learn: run stopped: " + detail)
        return 2

    conn = None
    try:
        conn = idx.open_for_index(state)
        idx.index(conn, reader, cfg["transcripts_root"])
        candidates, counts = find_candidates(conn, state, cfg, rs, now_ts)
    except (review.ReviewError, sqlite3.Error, OSError) as exc:
        if conn is not None:
            conn.close()
        if isinstance(exc, review.ReviewError):
            return stop_failed("state", one_line(exc))
        return stop_failed("index", "indexing failed (try: kb-learn index --full)")
    log.event("candidates", count=len(candidates), indexed=counts["indexed"])

    def counted(system_prompt, input_text, model, max_budget):
        nonlocal calls
        calls += 1
        return review.default_runner(system_prompt, input_text, model, max_budget)

    def counted_judge(system_prompt, input_text, model, max_budget):
        nonlocal judge_calls
        judge_calls += 1
        return review.default_runner(system_prompt, input_text, model, max_budget)

    def auth_stop(session_id):
        summary["status"] = "auth-failed"
        fill_spend()
        on_auth_failure({"state": state, "run_state": rs, "token_mtime_ns": token_mtime_ns(),
                         "session_id": session_id, "log": log})
        _finish(rs, state, "auth-failed")
        if args.json:
            print(json.dumps(summary))
        err("kb-learn: the token was refused (invalid or expired): replace the token file, then run again")
        return 2

    judge_run = {"ctx": None, "stopped": False, "tried": set()}

    def unjudged_items(session_id):
        """The valid staged proposals still needing a judgment (this session's, or every one for None), in order.
        An id that two sessions share is never judged."""
        items = decide.scan_staged(state)
        ambiguous = decide.ambiguous_ids(items)
        judgments = judge.load_judgments(state)
        return [s for s in items if s.record is not None and s.id not in ambiguous and s.id not in judge_run["tried"]
                and (session_id is None or s.folder == session_id)
                and judge.needs_judging(judgments, s.id, s.record["created_at"], cfg["judge_max_attempts"])]

    def still_staged(staged):
        try:
            record = decide.validate_staged(decide.read_staged_file(staged.path), staged.folder)
        except decide.Invalid:
            return False
        return record["created_at"] == staged.record["created_at"]

    def judge_pass(session_id):
        """Judge the proposals of one session (or every leftover one). A refusal or a failure leaves a proposal
        unjudged: no strike, no backoff change. Raises review.AuthError only."""
        if judge_run["stopped"]:
            return
        label = session_id or ""
        try:
            items = unjudged_items(session_id)
        except (review.ReviewError, OSError):
            judge_run["stopped"] = True
            log.event("judge-skipped", label, reason="state")
            return
        for position, staged in enumerate(items):
            left = len(items) - position
            if clock() - started >= cfg["run_max_minutes"] * 60:
                log.event("judge-skipped", label, reason="time-cap", count=left)
                return
            if round(spent_usd() + judge_cap, 6) > cfg["run_max_usd"]:
                log.event("judge-skipped", label, reason="spend", count=left)
                return
            try:
                with review.review_lock(state):
                    if not still_staged(staged):
                        continue
                    if judge_run["ctx"] is None:
                        judge_run["ctx"] = judge.make_context(cfg, judge.load_corpus(review.kb_root()),
                                                              review.make_leak_scanner())
                    ctx = judge_run["ctx"]
                    judge_run["tried"].add(staged.id)
                    created = staged.record["created_at"]
                    try:
                        judgment = judge.judge_proposal(staged.record, ctx, counted_judge)
                    except judge.JudgeFailure as exc:
                        # kind model: refused before any call, so no attempt counts.
                        if exc.kind != "model":
                            judge.record_failure(state, staged.id, created, ctx.model)
                        log.event("judge-fail", label, id=staged.id, kind=exc.kind)
                        continue
                    stored = judge.record_judgment(state, staged.id, created, judgment, ctx.model)
                    summary["judged"] += 1
                    log.event("judge-ok", label, id=staged.id, verdict=stored["verdict"], reason=stored["reason"])
            except review.AuthError:
                raise
            except review.ReviewBusy:
                judge_run["stopped"] = True
                log.event("judge-skipped", label, reason="busy", count=left)
                return
            except (review.ReviewError, OSError):
                judge_run["stopped"] = True
                log.event("judge-skipped", label, reason="state", count=left)
                return

    cap = float(review.MAX_BUDGET_USD)
    result = "ok"
    runner_failures_in_a_row = 0
    try:
        for candidate in candidates:
            session_id = candidate["session_id"]
            if summary["sessions"] >= cfg["run_max_sessions"]:
                break
            if clock() - started >= cfg["run_max_minutes"] * 60:
                result = "time-cap"
                log.event("stop", reason="time-cap", sessions=summary["sessions"])
                break
            if round(spent_usd() + cap, 6) > cfg["run_max_usd"]:
                result = "spend-cap"
                log.event("stop", reason="spend-cap", sessions=summary["sessions"], calls=calls + judge_calls)
                break
            summary["sessions"] += 1
            try:
                outcome = review.review_session(conn, state, session_id, cfg, cfg["model"], counted,
                                                review.kb_root())
            except review.AuthError:
                return auth_stop(session_id)
            except review.ReviewBusy:
                summary["status"] = "busy"
                _finish(rs, state, "busy")
                log.event("stop", session_id, reason="review-busy")
                if args.json:
                    print(json.dumps(summary))
                if if_due:
                    return 0
                err("kb-learn: another review is running")
                return 2
            except (review.SchemaError, ValueError) as exc:
                reason_text = str(exc) if isinstance(exc, review.SchemaError) else "model output was not valid text"
                entry = record_session_failure(rs, session_id, reason_text)
                summary["failed"] += 1
                save_run_state(state, rs)
                log.event("session-failed", session_id, count=entry["count"],
                          permanent=int(entry["failed_permanently"]))
                runner_failures_in_a_row = 0
                continue
            except review.RunnerError as exc:
                # A timeout, a non-zero exit or an error envelope that is not an auth failure: strike this session and try
                # the next one, so one poison session cannot sit at the head of the queue. Two in a row look like an outage.
                entry = record_session_failure(rs, session_id, one_line(exc))
                summary["failed"] += 1
                save_run_state(state, rs)
                log.event("session-failed", session_id, count=entry["count"],
                          permanent=int(entry["failed_permanently"]), cause="runner")
                runner_failures_in_a_row += 1
                if runner_failures_in_a_row >= MAX_RUNNER_FAILURES_IN_A_ROW:
                    return stop_failed("runner", one_line(exc))
                continue
            except (review.ReviewError, OSError, sqlite3.Error) as exc:
                detail = one_line(exc) if isinstance(exc, review.ReviewError) else (exc.strerror or type(exc).__name__)
                return stop_failed("other", one_line(detail))
            runner_failures_in_a_row = 0
            rs["sessions"].pop(session_id, None)
            summary["proposals"] += outcome.get("proposals", 0)
            save_run_state(state, rs)
            log.event("session-ok", session_id, status=outcome["status"], proposals=outcome.get("proposals", 0))
            if judge_enabled(cfg) and outcome.get("proposals", 0) > 0:
                try:
                    judge_pass(session_id)
                except review.AuthError:
                    return auth_stop(session_id)
        if judge_enabled(cfg):
            try:
                judge_pass(None)
            except review.AuthError:
                return auth_stop("")
    finally:
        conn.close()
    rs["consecutive_failures"] = 0
    summary["status"] = result
    fill_spend()
    _finish(rs, state, result)
    log.event("run-end", status=result, sessions=summary["sessions"], proposals=summary["proposals"],
              failed=summary["failed"], calls=calls + judge_calls, judge_calls=judge_calls,
              judged=summary["judged"])
    _emit(args, summary)
    return 0


# ---------------------------------------------------------------- dry run and status

def dry_run(args, cfg, state):
    """List what a run would do and why not. Calls nothing, writes nothing, takes no lock, does not index."""
    rs = load_run_state(state)
    now_ts = clock()
    token_mtime = token_mtime_ns()
    due, reason, next_due = decide_due(rs, cfg, now_ts, token_mtime, honour_interval=True)
    report = {"due": due, "due_reason": reason, "token": "present" if token_mtime is not None else "missing",
              "index": "none", "candidates": 0, "would_review": []}
    try:
        conn = idx.open_existing(state)
    except (idx.IndexError_, sqlite3.Error) as exc:
        raise RunError("index unusable: " + one_line(exc))
    if conn is not None:
        report["index"] = "present"
        try:
            found, counts = find_candidates(conn, state, cfg, rs, now_ts)
        finally:
            conn.close()
        report["candidates"] = len(found)
        report["excluded"] = {k: v for k, v in counts.items() if k != "indexed"}
        report["indexed_sessions"] = counts["indexed"]
        report["would_review"] = [
            {"session": c["session_id"][:8], "last_activity": iso(c["last_activity"] / 1e9),
             "human_turns": c["human_turns"]} for c in found[:min(cfg["run_max_sessions"], max_calls(cfg))]]
    report["limits"] = {"max_sessions": cfg["run_max_sessions"], "max_minutes": cfg["run_max_minutes"],
                        "max_usd_worst_case": cfg["run_max_usd"]}
    if judge_enabled(cfg):
        leftover = count_leftover(state, cfg)
        report["judge"] = {"model": cfg["judge_model"], "max_usd_per_call": cfg["judge_max_usd_per_call"],
                           "max_calls": judge_call_bound(cfg, leftover), "leftover_unjudged": leftover,
                           "worst_case_usd": worst_case_bound(cfg, leftover)}
    if args.json:
        print(json.dumps(report))
        return 0
    print("due: %s (%s)" % ("yes" if due else "no", reason))
    if next_due is not None and not due:
        print("next_due: " + iso(next_due))
    print("token: " + report["token"])
    print("index: " + report["index"])
    print("candidates: %d" % report["candidates"])
    for key, value in report.get("excluded", {}).items():
        print("excluded_%s: %d" % (key, value))
    for item in report["would_review"]:
        print("would_review: %s last_activity=%s human_turns=%d" % (item["session"], item["last_activity"], item["human_turns"]))
    print("limits: %d sessions, %d minutes, USD %.2f worst case" % (
        cfg["run_max_sessions"], cfg["run_max_minutes"], cfg["run_max_usd"]))
    if "judge" in report:
        print("judge: %s, up to %d calls (%d unjudged now) at USD %g, USD %.2f worst case for the run" % (
            report["judge"]["model"], report["judge"]["max_calls"], report["judge"]["leftover_unjudged"],
            report["judge"]["max_usd_per_call"], report["judge"]["worst_case_usd"]))
    return 0


def status_lines(state, cfg, reviewed):
    """Lines for kb-learn status. Raises RunError on a bad run-state.json."""
    rs = load_run_state(state)
    token_mtime = token_mtime_ns()
    due, reason, next_due = decide_due(rs, cfg, clock(), token_mtime, honour_interval=True)
    lines = []
    if rs["last_run_started"]:
        lines.append("last_run: %s (%s)" % (rs["last_run_started"], rs["last_run_result"] or "unknown"))
    else:
        lines.append("last_run: never")
    if reason == "auth-failed":
        lines.append("next_due: blocked until the token file is replaced")
    elif due:
        lines.append("next_due: now")
    else:
        lines.append("next_due: " + iso(next_due))
    lines.append("consecutive_failures: %d" % rs["consecutive_failures"])
    lines.append("auth_failed: " + ("yes (replace the token file)" if rs["auth_failed"] is not None else "no"))
    failed = failed_permanently_ids(rs, reviewed)
    lines.append("failed_permanently: %d" % len(failed))
    for sid in failed:
        lines.append("failed_permanently_session: %s (%s)" % (sid[:8], rs["sessions"][sid]["reason"]))
    return lines
