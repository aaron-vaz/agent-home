"""The reviewer token's expiry record and its notices.

The token file (~/.config/agent-evals/claude-token) is the per-machine switch for the unattended run. Next to it
sits claude-token.meta.json: when the token was created and how long it lives. The record holds no secret.
Nothing here prints or logs the token. The clock comes from the caller, so this module never reads the time.
"""
from __future__ import annotations

import datetime
import fcntl
import getpass
import json
import os
import re
import secrets
import stat
import sys

import notify
import review

META_NAME = "claude-token.meta.json"
NOTIFY_STATE_NAME = "notify-state.json"
NOTIFY_LOCK_NAME = ".notify.lock"
LIFETIME_DAYS = 365
MAX_LIFETIME_DAYS = 3650
WARN_DAYS = 30
THRESHOLDS = (30, 7, 1)
SOURCES = ("token-set", "adopt")
META_KEYS = ("created", "lifetime_days", "source")
TOKEN_RE = re.compile(r"[\x21-\x7e]{20,4096}")
TOKEN_READ_CHARS = 8192
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
DAY = 86400


class TokenError(review.ReviewError):
    """The message is safe to print."""


def fmt_time(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime(TIME_FORMAT)


def parse_time(text):
    return datetime.datetime.strptime(text, TIME_FORMAT).replace(tzinfo=datetime.timezone.utc).timestamp()


def config_dir():
    return review._config_dir()


def token_file():
    return review.token_path()


def meta_path():
    return os.path.join(config_dir(), META_NAME)


def write_private(path, text):
    """Atomic write, mode 600 whatever the umask: a temp file in the same dir, then os.replace."""
    tmp = os.path.join(os.path.dirname(path), ".%s-%s.tmp" % (os.path.basename(path), secrets.token_hex(6)))
    old_umask = os.umask(0o077)
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.lexists(tmp):
                os.remove(tmp)
    finally:
        os.umask(old_umask)


def _read_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"), object_pairs_hook=review._pairs,
                          parse_constant=review._no_constant)


def load_meta():
    """The meta dict, or None when there is no file. Raises TokenError on a file with an unexpected shape."""
    path = meta_path()
    if not os.path.lexists(path):
        return None
    try:
        data = _read_json(path)
    except Exception:
        raise TokenError("token meta is not valid JSON: " + path)
    valid = isinstance(data, dict) and set(data) == set(META_KEYS)
    if valid:
        life = data["lifetime_days"]
        valid = (isinstance(data["created"], str) and isinstance(life, int) and not isinstance(life, bool)
                 and 1 <= life <= MAX_LIFETIME_DAYS and data["source"] in SOURCES)
    if valid:
        try:
            parse_time(data["created"])
        except ValueError:
            valid = False
    if not valid:
        raise TokenError("token meta has an unexpected shape: " + path)
    return data


def token_exists():
    try:
        return stat.S_ISREG(os.stat(token_file()).st_mode)
    except OSError:
        return False


def compute(now_ts):
    """The token's state. state: ok, warn, expired, no-meta or no-token. days_left is a floor, 0 once expired."""
    info = {"state": "no-token", "days_left": None, "created": None, "expires": None, "source": None}
    if not token_exists():
        return info
    meta = load_meta()
    if meta is None:
        info["state"] = "no-meta"
        return info
    expires_ts = parse_time(meta["created"]) + meta["lifetime_days"] * DAY
    remaining = expires_ts - now_ts
    info.update(created=meta["created"], expires=fmt_time(expires_ts), source=meta["source"])
    if remaining <= 0:
        info.update(state="expired", days_left=0)
        return info
    days_left = int(remaining // DAY)
    info.update(state="warn" if days_left <= WARN_DAYS else "ok", days_left=days_left)
    return info


def notice_line(info):
    """The one-line notice for status --line, or an empty string when nothing needs saying."""
    state = info["state"]
    if state == "warn":
        days = info["days_left"]
        return "kb-learn: reviewer token expires in %d day%s (kb-learn token set)" % (days, "" if days == 1 else "s")
    if state == "expired":
        return "kb-learn: reviewer token has expired (kb-learn token set)"
    if state == "no-meta":
        return "kb-learn: reviewer token has no expiry record (kb-learn token adopt)"
    return ""


def status_lines(info):
    lines = ["token: " + info["state"]]
    if info["state"] in ("ok", "warn", "expired"):
        lines += ["token_days_left: %d" % info["days_left"], "token_created: " + info["created"],
                  "token_expires: " + info["expires"]]
    return lines


# ---------------------------------------------------------------- set and adopt

def read_new_token(stream):
    """One line from stdin (a terminal gets a hidden prompt). The text is never echoed back, not even in an error."""
    try:
        if stream.isatty():
            text = getpass.getpass("reviewer token (input is hidden): ")
        else:
            text = stream.read(TOKEN_READ_CHARS)
    except (EOFError, OSError, UnicodeError):
        raise TokenError("no token on stdin")
    text = text.strip()
    if not TOKEN_RE.fullmatch(text):
        raise TokenError("token refused: expected one line of 20 to 4096 printable characters without spaces")
    return text


def _ensure_config_dir():
    try:
        os.makedirs(config_dir(), mode=0o700, exist_ok=True)
    except OSError as exc:
        raise TokenError("cannot prepare %s: %s" % (config_dir(), exc.strerror))


def _write_meta(created_ts, source):
    meta = {"created": fmt_time(created_ts), "lifetime_days": LIFETIME_DAYS, "source": source}
    write_private(meta_path(), json.dumps(meta, indent=2, sort_keys=True) + "\n")
    return meta


def set_token(stream, now_ts):
    """Write the token file and a fresh meta. Returns the meta. The token is not printed."""
    token = read_new_token(stream)
    _ensure_config_dir()
    try:
        write_private(token_file(), token + "\n")
        return _write_meta(int(now_ts), "token-set")
    except OSError as exc:
        raise TokenError("cannot write the token files: " + (exc.strerror or "error"))


def adopt(force):
    """Record the existing token file's mtime as its creation time. Returns the meta."""
    if not token_exists():
        raise TokenError("no token file to adopt: " + token_file())
    if os.path.lexists(meta_path()) and not force:
        raise TokenError("token meta already exists: use --force to replace it")
    try:
        return _write_meta(int(os.stat(token_file()).st_mtime), "adopt")
    except OSError as exc:
        raise TokenError("cannot write the token meta: " + (exc.strerror or "error"))


# ---------------------------------------------------------------- notifications

NOTIFY_STATE_KEYS = ("token_created", "sent")
KEYS_SENT = ("30", "7", "1", "expired")


def _load_notify_state(state, created):
    """The thresholds already sent for this token. A missing, strange or other-token file counts as nothing sent."""
    try:
        data = _read_json(os.path.join(state, NOTIFY_STATE_NAME))
    except Exception:
        return []
    if not (isinstance(data, dict) and set(data) == set(NOTIFY_STATE_KEYS) and data["token_created"] == created
            and isinstance(data["sent"], list) and all(item in KEYS_SENT for item in data["sent"])):
        return []
    return list(data["sent"])


def crossed(info):
    if info["state"] == "expired":
        return list(KEYS_SENT)
    return [str(t) for t in THRESHOLDS if info["days_left"] <= t]


def notify_if_due(state, info, log):
    """Send the notice for a threshold not yet sent: one message for the most severe, every crossed one marked.

    A threshold is marked only when a channel delivered, so a machine with no channel yet is told later.
    Returns True when a message went out.
    """
    if info["state"] not in ("warn", "expired"):
        return False
    fd = _take_notify_lock(state)
    if fd is None:
        return False
    try:
        return _notify_locked(state, info, log)
    finally:
        os.close(fd)


def _take_notify_lock(state):
    """Non-blocking exclusive flock on <state>/.notify.lock, or None when another process is sending (it sends
    the one message) or the lock cannot be made. Parallel session starts and the hourly job then send once."""
    try:
        fd = os.open(os.path.join(state, NOTIFY_LOCK_NAME), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return None
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def _notify_locked(state, info, log):
    created = info["created"]
    sent = _load_notify_state(state, created)
    crossed_now = crossed(info)
    if all(key in sent for key in crossed_now):
        return False
    if "expired" in crossed_now:
        results = notify.send(notify.EVENT_EXPIRED, notify.MSG_EXPIRED, log)
    else:
        results = notify.send(notify.EVENT_EXPIRING, notify.expiry_message(info["days_left"]), log,
                              days=info["days_left"])
    if not notify.delivered(results):
        return False
    write_private(os.path.join(state, NOTIFY_STATE_NAME), json.dumps(
        {"token_created": created, "sent": [k for k in KEYS_SENT if k in set(sent) | set(crossed_now)]},
        indent=2, sort_keys=True) + "\n")
    log.event("token-notified", state=info["state"])
    return True


def check(state, now_ts, log, send):
    """The cheap, offline check. Returns (info, notice line). With send, tells the person once per threshold."""
    info = compute(now_ts)
    if send:
        notify_if_due(state, info, log)
    return info, notice_line(info)
