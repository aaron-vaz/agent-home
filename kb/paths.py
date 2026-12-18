"""Where mnemosyne keeps its config and state. Nothing here creates a directory.

Import from a script outside kb/ (leakcheck runs as `python3 -I`, which keeps the script dir off sys.path):

    import os, sys
    sys.path.append(os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))  # kb/ is one level up
    import paths

Adjust the number of ".." to the script's depth below kb/. Python 3.9, stdlib only.
"""
from __future__ import annotations

import os

NAME = "mnemosyne"


def _env(environ):
    return os.environ if environ is None else environ


def _home(environ):
    return _env(environ).get("HOME") or os.path.expanduser("~")


def config_dir(environ=None):
    """~/.config/mnemosyne."""
    return os.path.join(_home(environ), ".config", NAME)


def config_file(name, environ=None):
    return os.path.join(config_dir(environ), name)


def state_dir(environ=None, xdg=True):
    """The mnemosyne state dir under XDG_STATE_HOME (else ~/.local/state).
    xdg=False ignores XDG_STATE_HOME (the leak-check log has always lived under HOME)."""
    xdg_state = _env(environ).get("XDG_STATE_HOME") if xdg else None
    return os.path.join(xdg_state or os.path.join(_home(environ), ".local", "state"), NAME)


def root_from_env(environ=None):
    """MNEMOSYNE_HOME when it holds kb/search-kb.sh; "" otherwise."""
    value = _env(environ).get("MNEMOSYNE_HOME") or ""
    if value and os.path.isfile(os.path.join(value, "kb", "search-kb.sh")):
        return value
    return ""
