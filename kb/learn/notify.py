"""Notifications for kb-learn: macOS, Linux desktop and Home Assistant. Each channel is failure-isolated.

The text is always a fixed template with numbers in it: never transcript, session or model text, and never the
token. A channel that fails returns "failed" and the caller logs an event name; nothing here raises to the caller.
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

import review

TITLE = "kb-learn"
MSG_REJECTED = "kb-learn: reviewer token rejected; run kb-learn token set"
MSG_EXPIRED = "kb-learn: reviewer token has expired; run kb-learn token set"
MSG_TEST = "kb-learn: notification test"
CONFIG_KEYS = ("ha_url", "ha_notify_service", "ha_token_file")
SERVICE_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
CHANNELS = ("macos", "linux", "ha")
TIMEOUT_SECONDS = 5
# A module variable so tests can stand in for another platform.
PLATFORM = sys.platform


class ConfigError(Exception):
    """The message is safe to print."""


def expiry_message(days_left):
    return "kb-learn: reviewer token expires in %d day%s; run kb-learn token set" % (
        days_left, "" if days_left == 1 else "s")


def config_path():
    return os.path.expanduser("~/.config/agent-home/notify.json")


def load_config():
    """The Home Assistant settings, or None when there is no config file. Raises ConfigError on a bad one."""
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
    for key in ("ha_url", "ha_token_file"):
        if not isinstance(obj.get(key), str) or not obj[key]:
            raise ConfigError("notify config needs %s as a string" % key)
    service = obj.get("ha_notify_service", "notify")
    if not isinstance(service, str) or not SERVICE_RE.fullmatch(service):
        raise ConfigError("notify config ha_notify_service must be a service name such as notify")
    if not os.path.isabs(obj["ha_token_file"]):
        raise ConfigError("notify config ha_token_file must be an absolute path")
    _check_token_file_path(obj["ha_token_file"])
    try:
        parts = urllib.parse.urlsplit(obj["ha_url"])
        host = parts.hostname
        parts.port
    except ValueError:
        raise ConfigError("notify config ha_url is not a valid URL")
    if parts.scheme not in ("http", "https") or not host or parts.username is not None \
            or parts.query or parts.fragment:
        raise ConfigError("notify config ha_url must be an http or https URL without credentials or a query")
    endpoint = "%s://%s%s/api/services/notify/%s" % (parts.scheme, parts.netloc, parts.path.rstrip("/"), service)
    return {"endpoint": endpoint, "token_file": obj["ha_token_file"]}


def _check_token_file_path(path):
    """The Home Assistant token file is its own file: never a symlink, never the reviewer's token file, whose
    contents would otherwise go to ha_url as a Bearer header."""
    if os.path.islink(path):
        raise ConfigError("notify config ha_token_file must not be a symlink")
    try:
        reviewer = os.path.realpath(review.token_path())
    except (OSError, ValueError):
        return
    if os.path.realpath(path) == reviewer:
        raise ConfigError("notify config ha_token_file must not be the reviewer token file")


def _read_ha_token(path):
    info = os.stat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        raise ConfigError("ha token file must be a regular file with mode 600")
    with open(path, "r", encoding="utf-8") as fh:
        token = "".join(fh.read().split())
    if not token:
        raise ConfigError("ha token file is empty")
    return token


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The bearer token must never follow a redirect to another place."""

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


def _send_ha(message):
    config = load_config()
    if config is None:
        return "skipped"
    token = _read_ha_token(config["token_file"])
    body = json.dumps({"message": message, "title": TITLE}).encode("utf-8")
    request = urllib.request.Request(
        config["endpoint"], data=body, method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    # No proxy from the environment: the token goes to the configured host only.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
        return "ok" if 200 <= response.status < 300 else "failed"


def send(message, log=None):
    """Send one fixed message on every channel. Returns {channel: ok|skipped|failed}. Never raises."""
    results = {}
    for name, channel in (("macos", _send_macos), ("linux", _send_linux), ("ha", _send_ha)):
        try:
            status = channel(message)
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
