"""Notifications for kb-learn: macOS, Linux desktop and Home Assistant. Each channel is failure-isolated.

The text is always a fixed template with numbers in it: never transcript, session or model text, and never the
token. Home Assistant gets an event code (and days left), never text. A channel that fails returns "failed" and the caller logs an event name; nothing here raises to the caller.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

_KB_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if _KB_DIR not in sys.path:
    sys.path.append(_KB_DIR)

import paths  # noqa: E402
import review  # noqa: E402

TITLE = "kb-learn"
MSG_REJECTED = "kb-learn: reviewer token rejected; run kb-learn token set"
MSG_EXPIRED = "kb-learn: reviewer token has expired; run kb-learn token set"
MSG_TEST = "kb-learn: notification test"
# What the Home Assistant automation receives. The wording lives in the automation, never in the client.
EVENT_REJECTED = "token_rejected"
EVENT_EXPIRED = "token_expired"
EVENT_EXPIRING = "token_expiring"
EVENT_TEST = "test"
EVENTS = (EVENT_REJECTED, EVENT_EXPIRED, EVENT_EXPIRING, EVENT_TEST)
MIN_DAYS, MAX_DAYS = 0, 365
CONFIG_KEYS = ("ha_webhook_file",)
WEBHOOK_PATH_RE = re.compile(r"/api/webhook/notify-[A-Za-z0-9_-]{8,128}")
MAX_WEBHOOK_FILE_BYTES = 4096
CHANNELS = ("macos", "linux", "ha")
TIMEOUT_SECONDS = 5
# A module variable so tests can stand in for another platform.
PLATFORM = sys.platform


class ConfigError(Exception):
    """The message is safe to print. It never holds the webhook URL or its id: the id is the credential."""


def expiry_message(days_left):
    return "kb-learn: reviewer token expires in %d day%s; run kb-learn token set" % (
        days_left, "" if days_left == 1 else "s")


def config_path():
    return paths.config_file("notify.json")


def load_config():
    """The Home Assistant settings ({"url": ...}), or None when there is no config file. Raises ConfigError on a
    bad config, a bad webhook file or a bad URL."""
    path = config_path()
    try:
        info = os.stat(path)
    except FileNotFoundError:
        return None
    except OSError:
        raise ConfigError("notify config unreadable: " + path)
    if not stat.S_ISREG(info.st_mode):
        raise ConfigError("notify config is not a regular file: " + path)
    if info.st_mode & 0o077:
        raise ConfigError("notify config is group or other accessible, run: chmod 600 " + path)
    try:
        with open(path, "rb") as fh:
            obj = json.loads(fh.read().decode("utf-8"), object_pairs_hook=review._pairs,
                             parse_constant=review._no_constant)
    except Exception:
        raise ConfigError("notify config is not valid JSON (duplicate keys and NaN are rejected): " + path)
    if not isinstance(obj, dict):
        raise ConfigError("notify config is not a JSON object: " + path)
    unknown = sorted(set(obj) - set(CONFIG_KEYS))
    if unknown:
        raise ConfigError("notify config has unknown keys: " + ", ".join(unknown))
    webhook_file = obj.get("ha_webhook_file")
    if not isinstance(webhook_file, str) or not webhook_file:
        raise ConfigError("notify config needs ha_webhook_file as a string")
    if "\0" in webhook_file or not os.path.isabs(webhook_file):
        raise ConfigError("notify config ha_webhook_file must be an absolute path")
    _check_webhook_file_path(webhook_file)
    return {"url": _read_webhook_url(webhook_file)}


def _check_webhook_file_path(path):
    """The webhook file is its own file: never a symlink. The reviewer token file is refused in _read_webhook_url,
    by inode, so a directory link or a hard link to it is caught too."""
    if os.path.islink(path):
        raise ConfigError("notify config ha_webhook_file must not be a symlink")


def _read_webhook_url(path):
    """The one-line URL in the webhook file, checked. O_NOFOLLOW and the fstat on the open descriptor close the gap
    between the path checks and the read. No message here names the URL or the path."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise ConfigError("ha_webhook_file cannot be opened") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ConfigError("ha_webhook_file must be a regular file")
        if info.st_mode & 0o077:
            raise ConfigError("ha_webhook_file must have mode 600, run chmod 600 on it")
        try:
            reviewer = os.stat(review.token_path())
        except (OSError, ValueError):
            reviewer = None
        if reviewer is not None and os.path.samestat(info, reviewer):
            raise ConfigError("notify config ha_webhook_file must not be the reviewer token file")
        data = os.read(fd, MAX_WEBHOOK_FILE_BYTES + 1)
    except OSError:
        raise ConfigError("ha_webhook_file cannot be read") from None
    finally:
        os.close(fd)
    if len(data) > MAX_WEBHOOK_FILE_BYTES:
        raise ConfigError("ha_webhook_file is too large")
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise ConfigError("ha_webhook_file must hold one ASCII URL") from None
    if text.endswith("\n"):
        text = text[:-1]
    if not text:
        raise ConfigError("ha_webhook_file is empty")
    if not all(33 <= ord(char) < 127 for char in text):
        raise ConfigError("ha_webhook_file must hold exactly one line with the URL and nothing else")
    return check_webhook_url(text)


def check_webhook_url(url):
    """The one validator for a webhook URL: the client reads the file with it and `notify setup` checks the URL it builds."""
    problem = "the URL in ha_webhook_file must be http or https, without credentials, a query or a fragment, " \
              "and its path must be /api/webhook/notify-<id> (id of 8 to 128 letters, digits, - or _)"
    if "?" in url or "#" in url:
        raise ConfigError(problem)
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
        parts.port
    except ValueError:
        raise ConfigError(problem) from None
    if parts.scheme not in ("http", "https") or not host or parts.username is not None \
            or parts.password is not None or parts.query or parts.fragment \
            or not WEBHOOK_PATH_RE.fullmatch(parts.path):
        raise ConfigError(problem)
    return url


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The webhook id is the credential: it must never follow a redirect to another place."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _run_argv(argv):
    try:
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _send_macos(message):
    exe = shutil.which("osascript") if PLATFORM == "darwin" else None
    if not exe:
        return "skipped"
    # The text travels as argv items; the script itself is fixed.
    script = ["-e", "on run argv", "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
              "-e", "end run"]
    return "ok" if _run_argv([exe] + script + [TITLE, message]) else "failed"


def _send_linux(message):
    exe = shutil.which("notify-send") if PLATFORM.startswith("linux") else None
    if not exe:
        return "skipped"
    return "ok" if _run_argv([exe, TITLE, message]) else "failed"


def event_payload(code, days=None):
    """The whole body the webhook gets: the event code, and days left (an int, 0 to 365) for token_expiring only."""
    if code not in EVENTS:
        raise ValueError("unknown event")
    payload = {"event": code}
    if code == EVENT_EXPIRING and isinstance(days, int) and not isinstance(days, bool):
        payload["days"] = max(MIN_DAYS, min(MAX_DAYS, days))
    return payload


def _send_ha(code, days):
    config = load_config()
    if config is None:
        return "skipped"
    body = json.dumps(event_payload(code, days)).encode("utf-8")
    request = urllib.request.Request(config["url"], data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    # No proxy from the environment: the webhook id goes to the configured host only.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    # Home Assistant answers 200 even when no automation took the request: a 2xx is not proof of delivery.
    with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
        return "ok" if 200 <= response.status < 300 else "failed"


def send_desktop(message, log=None):
    """The desktop channels only (macos, linux), same isolation as send. Never touches Home Assistant."""
    results = {}
    for name, channel in (("macos", _send_macos), ("linux", _send_linux)):
        try:
            status = channel(message)
        except Exception:
            status = "failed"
        results[name] = status
        if status == "failed" and log is not None:
            try:
                log.event("notify-%s-failed" % name)
            except Exception:
                pass
    return results


def send(code, message, log=None, days=None):
    """Send one event on every channel: the desktop channels show message, Home Assistant gets code (and days for
    token_expiring) and words it itself. Returns {channel: ok|skipped|failed}. Never raises."""
    results = {}
    channels = (("macos", lambda: _send_macos(message)), ("linux", lambda: _send_linux(message)),
                ("ha", lambda: _send_ha(code, days)))
    for name, channel in channels:
        try:
            status = channel()
        except Exception:
            # The text of these errors can name a path or a host: the event name is all that is kept.
            status = "failed"
        results[name] = status
        if status == "failed" and log is not None:
            try:
                log.event("notify-%s-failed" % name)
            except Exception:
                pass
    return results


def delivered(results):
    return any(status == "ok" for status in results.values())
