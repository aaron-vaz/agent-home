"""Harness-neutral turn schema and text cleaning for kb-learn."""
from __future__ import annotations

import re

TEXT_CAP = 20000

_OSC = r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"
_CSI = r"\x1b\[[0-?]*[ -/]*[@-~]"
_ESC_OTHER = r"\x1b[@-Z\\-_]"
ANSI_RE = re.compile("|".join((_OSC, _CSI, _ESC_OTHER)))
CONTROL_RE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean_text(s: str) -> str:
    s = ANSI_RE.sub("", s)
    s = s.replace("\r\n", "\n")
    return CONTROL_RE.sub("", s)


ORIGINS = ("human", "machine")


def build_turn(session_id, project, ts, idx, role, text, tools, origin=None, marked=True):
    """Return a turn dict, or None when the turn has no text and no tools.

    origin says who wrote a user turn: "human" (typed or chosen by the person) or "machine"
    (subagent report, notification, headless prompt, command output). Assistant turns are
    "machine". marked is False when no harness field decided the origin of a user turn.
    """
    if origin is None:
        origin = "human" if role == "user" else "machine"
    if origin not in ORIGINS:
        raise ValueError("unknown origin: " + repr(origin))
    text = clean_text(text)
    tools = list(tools)
    if not text.strip() and not tools:
        return None
    truncated = len(text) > TEXT_CAP
    if truncated:
        text = text[:TEXT_CAP]
    return {
        "session_id": session_id,
        "project": project,
        "ts": ts,
        "idx": idx,
        "role": role,
        "origin": origin,
        "marked": bool(marked),
        "text": text,
        "tools": tools,
        "truncated": truncated,
    }
