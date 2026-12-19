"""Monitoring events: one TSV row per event in a private, rotated log. Python 3.9, stdlib only.

The bash writer is kb/kb-events.sh; both produce the same row for the same ASCII input.
Import from another kb/ script: sys.path.insert(0, os.path.dirname(os.path.realpath(__file__))), then import kb_events.
"""
from __future__ import annotations

import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

_HERE = os.path.dirname(os.path.realpath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import paths  # noqa: E402

FIELDS = ("ts", "v", "event", "kind", "actor", "harness", "session", "agent", "project", "status", "ms", "n", "slugs", "detail")
EVENTS = ("push", "guard", "search", "open", "hook")
ACTORS = ("agent", "cli", "hook", "reviewer", "monitor")
STATUSES = ("ok", "empty", "late", "partial", "timeout", "error", "skipped")
USAGE_ACTORS = ("agent", "cli")
DETAIL_MAX = 120
SLUGS_MAX = 50
ID_MAX = 12
TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_NOT_ID = re.compile(r"[^A-Za-z0-9_-]")
_NOT_SLUG_CHAR = re.compile(r"[^A-Za-z0-9._: -]")
_SLUG_SEPARATORS = re.compile(r"[\x00-\x1f\x7f,]")
_DIGITS = re.compile(r"[0-9]+")
_TS = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def _env(environ):
    return os.environ if environ is None else environ


def _root():
    return os.path.dirname(_HERE)


def _text(value, limit=0):
    text = "" if value is None else str(value)
    if limit:
        text = text[:limit]
    return _CONTROL.sub(" ", text) or "-"


def _ident(value):
    text = _NOT_ID.sub("", "" if value is None else str(value))[:ID_MAX]
    return text or "-"


def _number(value):
    if isinstance(value, bool):
        return "0"
    if isinstance(value, float):
        value = int(value) if 0 <= value < 1e18 else 0
    text = str(value) if value is not None else ""
    if not _DIGITS.fullmatch(text):
        return "0"
    text = text.lstrip("0") or "0"
    return "0" if len(text) > 18 else text


def _slugs(value):
    if value is None:
        return "-"
    if not isinstance(value, str):
        value = ",".join(str(item) for item in value)
    cleaned = _NOT_SLUG_CHAR.sub("", _SLUG_SEPARATORS.sub(" ", value))
    out = []
    for token in cleaned.split(" "):
        private = token.endswith(":p")
        if private:
            token = token[:-2]
        token = token.replace(":", "")
        if not token:
            continue
        if len(out) >= SLUGS_MAX:
            break
        out.append(token + (":p" if private else ""))
    return ",".join(out) or "-"


def log_path(environ=None):
    env = _env(environ)
    return env.get("KB_EVENTS_LOG") or os.path.join(paths.state_dir(environ), "monitor", "events.log")


def _inside_clone(path):
    """True when the log's parent (symlinks resolved) is the clone or below it."""
    real = os.path.join(os.path.realpath(os.path.dirname(os.path.abspath(path))), os.path.basename(path))
    root = os.path.realpath(_root())
    return real == root or real.startswith(root + os.sep)


def _make_dirs(directory):
    missing = []
    current = directory
    while current and not os.path.isdir(current):
        missing.append(current)
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    for path in reversed(missing):
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            continue
        os.chmod(path, 0o700)


def record(event, kind, status, ms=0, n=0, slugs=(), detail="", session=None, agent=None,
           project=None, harness=None, actor=None, environ=None):
    """Append one row. Never raises, never prints."""
    try:
        env = _env(environ)
        if env.get("KB_EVENTS") == "off":
            return
        if event not in EVENTS or status not in STATUSES:
            return
        if not actor:
            actor = env.get("KB_EVENT_ACTOR")
            if actor not in ACTORS:
                if "KB_LEARN_CHILD" in env:
                    actor = "reviewer"
                elif env.get("KB_SESSION_ID"):
                    actor = "agent"
                else:
                    actor = "cli"
        if actor not in ACTORS:
            return
        path = log_path(environ)
        if _inside_clone(path):
            return
        if not harness:
            harness = "claude" if env.get("CLAUDECODE") else ""
        row = "\t".join((
            _text(env.get("KB_EVENTS_TS") or time.strftime(TS_FORMAT, time.gmtime())),
            "1", event, _text(kind), actor, _text(harness),
            _ident(session or env.get("KB_SESSION_ID")), _ident(agent), _text(project),
            status, _number(ms), _number(n), _slugs(slugs), _text(detail, DETAIL_MAX),
        )) + "\n"
        _make_dirs(os.path.dirname(os.path.abspath(path)))
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, row.encode("utf-8", "replace"))
        finally:
            os.close(fd)
    except Exception:
        pass


def _parse(raw):
    cols = raw.decode("utf-8", "replace").split("\t")
    if len(cols) != len(FIELDS):
        return None
    row = dict(zip(FIELDS, cols))
    if row["v"] != "1" or not row["ts"]:
        return None
    if row["event"] not in EVENTS or row["actor"] not in ACTORS or row["status"] not in STATUSES:
        return None
    if not _DIGITS.fullmatch(row["ms"]) or not _DIGITS.fullmatch(row["n"]):
        return None
    row["ms"] = int(row["ms"])
    row["n"] = int(row["n"])
    row["slugs"] = [] if row["slugs"] == "-" else row["slugs"].split(",")
    return row


def read_events(days=None, environ=None):
    """(rows, skipped): the log and its rotated files, oldest first; split on newline only."""
    rows = []
    skipped = 0
    try:
        path = log_path(environ)
        if _inside_clone(path):
            return [], 0
        cutoff = None
        if days is not None:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime(TS_FORMAT)
        for name in (path + ".3", path + ".2", path + ".1", path):
            try:
                with open(name, "rb") as handle:
                    data = handle.read()
            except OSError:
                continue
            lines = data.split(b"\n")
            if lines and lines[-1] == b"":
                lines.pop()
            for raw in lines:
                row = _parse(raw)
                if row is None or (cutoff and not _TS.fullmatch(row["ts"])):
                    skipped += 1
                    continue
                if cutoff and row["ts"] < cutoff:
                    continue
                rows.append(row)
    except Exception:
        pass
    return rows, skipped


def usage_only(rows):
    """The one filter for usage figures: rows an agent or a person caused."""
    return [row for row in rows if row["actor"] in USAGE_ACTORS]


def rotate(max_bytes=5 * 1024 * 1024, environ=None):
    """Shift log -> .1 -> .2 -> .3 once the log reaches max_bytes. Returns at once when another process holds the lock."""
    fd = -1
    try:
        path = log_path(environ)
        if fcntl is None or _inside_clone(path) or os.path.getsize(path) < max_bytes:
            return
        fd = os.open(path + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return
        if os.path.getsize(path) < max_bytes:
            return
        for src, dst in ((path + ".2", path + ".3"), (path + ".1", path + ".2"), (path, path + ".1")):
            if os.path.exists(src):
                os.replace(src, dst)
                os.chmod(dst, 0o600)
    except Exception:
        pass
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
