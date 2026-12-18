"""Where mnemosyne keeps its config and state, with a read fallback to the names used before the rename.

A directory resolves to the new one when it exists, else the legacy one when it exists, else the new one. Nothing
here creates a directory: a reader that created the new dir while the legacy one holds the data would split the state.

Import from a script outside kb/ (leakcheck runs as `python3 -I`, which keeps the script dir off sys.path):

    import os, sys
    sys.path.append(os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))  # kb/ is one level up
    import paths

Adjust the number of ".." to the script's depth below kb/. Python 3.9, stdlib only.
"""
from __future__ import annotations

import os

NAME = "mnemosyne"
LEGACY_NAME = "agent-home"  # legacy agent-home


def _env(environ):
    return os.environ if environ is None else environ


def _home(environ):
    return _env(environ).get("HOME") or os.path.expanduser("~")


def _resolve(base, environ=None):
    new = os.path.join(base, NAME)
    legacy = os.path.join(base, LEGACY_NAME)
    if os.path.isdir(new) or not os.path.isdir(legacy):
        return new
    return legacy


def config_dir(environ=None):
    """~/.config/mnemosyne, or the legacy ~/.config/agent-home (legacy agent-home) while only that exists. Creates nothing."""
    return _resolve(os.path.join(_home(environ), ".config"), environ)


def config_file(name, environ=None):
    return os.path.join(config_dir(environ), name)


def state_dir(environ=None, xdg=True):
    """The mnemosyne state dir under XDG_STATE_HOME (else ~/.local/state), with the same legacy fallback.
    xdg=False ignores XDG_STATE_HOME (the leak-check log has always lived under HOME)."""
    xdg = _env(environ).get("XDG_STATE_HOME") if xdg else None
    return _resolve(xdg if xdg else os.path.join(_home(environ), ".local", "state"), environ)


def root_from_env(environ=None):
    """MNEMOSYNE_HOME, else the legacy AGENT_HOME (legacy agent-home), each only when it holds kb/search-kb.sh; "" if neither."""
    env = _env(environ)
    for key in ("MNEMOSYNE_HOME", "AGENT_HOME"):  # legacy agent-home
        value = env.get(key) or ""
        if value and os.path.isfile(os.path.join(value, "kb", "search-kb.sh")):
            return value
    return ""
