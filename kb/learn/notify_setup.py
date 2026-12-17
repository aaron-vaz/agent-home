"""kb-learn notify setup: make the per-machine Home Assistant webhook (or, with --desktop-only, check the desktop channels).

The webhook id is the credential. It is made here, shown once to a human at a terminal, and never logged or put in an
error. Nothing else prints it and the URL is never printed. --desktop-only makes no id, writes no file and prints nothing secret.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import socket
import stat
import sys
import urllib.parse

import decide
import notify
import review

ConfigError = notify.ConfigError
SHOW_QUESTION = "Show the webhook id on this terminal?"
SHOW_ANSWERS = ("y", "Y", "yes", "Yes", "YES")
MACHINE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")
ID_PREFIX = "notify-kb-learn-"
DEFAULT_FILE = "~/.config/agent-home/ha-webhook"
BLUEPRINT = "docs/ha/kb_learn_notice.yaml"
MAX_CONFIG_BYTES = 4096


def default_machine():
    """The short host name, lowercased and cut to the machine pattern. May come back empty or invalid."""
    name = socket.gethostname().lower().split(".")[0]
    return re.sub(r"[^a-z0-9-]+", "-", name).strip("-")[:31].strip("-")


def check_machine(value):
    name = default_machine() if value is None else value
    if not MACHINE_RE.fullmatch(name):
        raise ConfigError("machine name must be 1 to 31 lowercase letters, digits or - and start with a letter or "
                          "digit: pass --machine NAME")
    return name


def check_base_url(base):
    problem = "--base-url must be http or https with a host and an optional port, and no path, credentials, " \
              "query or fragment"
    if not base or not all(33 <= ord(char) < 127 for char in base) or "?" in base or "#" in base:
        raise ConfigError(problem)
    try:
        parts = urllib.parse.urlsplit(base)
        host = parts.hostname
        parts.port
    except ValueError:
        raise ConfigError(problem) from None
    if parts.scheme not in ("http", "https") or not host or parts.netloc.endswith(":") \
            or parts.username is not None or parts.password is not None or parts.path not in ("", "/"):
        raise ConfigError(problem)
    return base[:-1] if parts.path == "/" else base


def check_file_arg(value):
    path = os.path.expanduser(value)
    if "\0" in path or not os.path.isabs(path):
        raise ConfigError("--file must be an absolute path (after ~ expansion)")
    return os.path.normpath(path)


def inspect_target(path, label):
    """True when path exists as a plain regular file, False when it is absent. Refuses a symlink, another kind of
    file and the reviewer token file."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        info = None
    except OSError:
        raise ConfigError("%s cannot be inspected: %s" % (label, path)) from None
    same_name = False
    try:
        token = review.token_path()
        same_name = os.path.realpath(path) == os.path.realpath(token)
        reviewer = os.stat(token)
    except (OSError, ValueError):
        reviewer = None
    if same_name:
        raise ConfigError("%s must not be the reviewer token file: %s" % (label, path))
    if info is None:
        return False
    if stat.S_ISLNK(info.st_mode):
        raise ConfigError("%s must not be a symlink: %s" % (label, path))
    if not stat.S_ISREG(info.st_mode):
        raise ConfigError("%s is not a regular file: %s" % (label, path))
    if reviewer is not None and os.path.samestat(info, reviewer):
        raise ConfigError("%s must not be the reviewer token file: %s" % (label, path))
    return True


def ensure_dir(directory):
    """Create missing folders with mode 700, whatever the umask."""
    missing = []
    probe = directory
    while not os.path.lexists(probe):
        missing.append(probe)
        probe = os.path.dirname(probe)
    for folder in reversed(missing):
        os.mkdir(folder, 0o700)
        os.chmod(folder, 0o700)


def write_private(path, text):
    """A temp file in the same folder, created exclusively with mode 600, synced, then renamed over path."""
    ensure_dir(os.path.dirname(path))
    tmp = os.path.join(os.path.dirname(path), ".%s-%s.tmp" % (os.path.basename(path), secrets.token_hex(6)))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fd = None
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if fd is not None:
            os.close(fd)
        if os.path.lexists(tmp):
            os.remove(tmp)


def plan_config(config_path, webhook_path, rotate):
    """"keep" when notify.json already names webhook_path (mode 600), "write" otherwise. Refuses a different
    config without rotate. Messages name the file, never its content."""
    if not inspect_target(config_path, "notify.json"):
        return "write"
    same = False
    info = os.stat(config_path)
    try:
        with open(config_path, "rb") as fh:
            same = json.loads(fh.read(MAX_CONFIG_BYTES).decode("utf-8"), object_pairs_hook=review._pairs,
                              parse_constant=review._no_constant) == {"ha_webhook_file": webhook_path}
    except (OSError, ValueError):
        same = False
    if not same and not rotate:
        raise ConfigError("notify.json already exists and differs: %s; run again with --rotate to replace it" % config_path)
    return "keep" if same and not info.st_mode & 0o077 else "write"


def setup(base_url, machine=None, file=None, rotate=False, out=None):
    """Make the webhook id, write the webhook file and notify.json, show the id on the terminal. Returns 0.
    Order: validate the arguments, the terminal gate, the file checks, a typed yes on the terminal, then the writes."""
    base = check_base_url(base_url)
    name = check_machine(machine)
    path = check_file_arg(DEFAULT_FILE if file is None else file)
    if not decide.has_terminal():
        raise ConfigError("notify setup needs a human at a terminal: the webhook id is a credential, and a run "
                          "without a terminal must not print it (an agent must never run this command; "
                          "on a machine without Home Assistant use --desktop-only)")
    config_path = notify.config_path()
    if inspect_target(path, "webhook file") and not rotate:
        raise ConfigError("webhook file already exists: %s; run again with --rotate to replace it (the old id "
                          "stops working, so update the automation too)" % path)
    action = plan_config(config_path, path, rotate)
    shown = "notify setup writes %s and %s, then prints the webhook id (a credential) on this terminal." % (
        path, config_path)
    if not decide.confirm_yes(shown, SHOW_QUESTION, SHOW_ANSWERS):
        raise decide.UsageError("notify setup not confirmed: no file was written")
    webhook_id = ID_PREFIX + name + "-" + secrets.token_hex(16)
    url = base + "/api/webhook/" + webhook_id
    notify.check_webhook_url(url)
    try:
        write_private(path, url + "\n")
    except OSError as exc:
        raise ConfigError("cannot write the webhook file %s (%s); no file was written" % (
            path, exc.strerror or type(exc).__name__)) from None
    try:
        if action == "write":
            write_private(config_path, json.dumps({"ha_webhook_file": path}) + "\n")
        notify.load_config()
    except (ConfigError, OSError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) else exc
        raise ConfigError("the webhook file was replaced (%s) but notify.json is not usable (%s): an earlier id no "
                          "longer works and the new id was not shown; fix that, then run setup again with "
                          "--rotate" % (path, reason or "error")) from None
    stream = out if out is not None else sys.stdout
    try:
        write_result(stream, name, webhook_id, path, config_path)
    except OSError as exc:
        raise ConfigError("the webhook file was replaced (%s) but the output failed (%s): an earlier id no longer "
                          "works and the new id was not shown; run setup again with --rotate" % (
                              path, exc.strerror or type(exc).__name__)) from None
    return 0


def write_result(stream, name, webhook_id, path, config_path):
    stream.write("machine: %s\n"
                 "webhook id (a credential: paste it into the blueprint form; keep it out of chat, repos and logs):\n"
                 "  %s\n"
                 "webhook file: %s\n"
                 "notify.json: %s\n"
                 "next:\n"
                 "  1. In Home Assistant import the blueprint %s and create the automation with this id.\n"
                 "  2. Run: kb-learn notify test (then check that the notification arrives on the phone).\n"
                 % (name, webhook_id, path, config_path, BLUEPRINT))
    stream.flush()


def desktop_only():
    """Test the desktop channels and say which channels are active. Writes nothing, prints nothing secret, needs no
    terminal, never calls Home Assistant."""
    results = notify.send_desktop(notify.MSG_TEST)
    values = set(results.values())
    desktop = "ok" if "ok" in values else "failed" if "failed" in values else "skipped"
    problem = None
    try:
        configured = notify.load_config() is not None
    except ConfigError as exc:
        configured, problem = False, str(exc)
    lines = ["desktop: %s" % desktop]
    if problem:
        lines.append("home assistant: invalid config (%s)" % problem)
    else:
        lines.append("home assistant: " + ("configured" if configured else "not configured"))
    if desktop != "ok" and not configured:
        lines.append("no channel is active on this machine: no desktop notifier (osascript, notify-send) works here")
    lines.append("To add Home Assistant later, run kb-learn notify setup --base-url URL (without --desktop-only).")
    print("\n".join(lines))
    return 2 if desktop == "failed" or problem else 0
