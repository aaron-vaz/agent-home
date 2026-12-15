"""Reader for Claude Code session transcripts (~/.claude/projects/<project>/<session>.jsonl)."""
from __future__ import annotations

import glob
import json
import os
import re

from normalize import build_turn

MAX_LINE_BYTES = 8 * 1024 * 1024
FAIL_CLOSED_BYTES = 10 * 1024
ROLES = ("user", "assistant")
TOOL_BLOCKS = ("tool_use", "server_tool_use")

_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_REMINDER_OPEN_RE = re.compile(r"<system-reminder>.*\Z", re.S)
_LOCAL_RE = re.compile(
    r"<(local-command-stdout|local-command-stderr|local-command-caveat)>.*?</\1>", re.S
)
_COMMAND_TAG_RE = re.compile(r"</?command-(?:name|message|args)>")
# Text the harness writes itself. Only used when origin.kind is absent: a turn with
# turnOrigin "human" can still carry the output of a command the person ran. Reminders are
# stripped first, because a person's prompt can follow an injected reminder.
_MACHINE_START_RE = re.compile(
    r"\s*(?:<(?:task-notification|teammate-message|bash-stdout|bash-stderr"
    r"|local-command-stdout|local-command-stderr|local-command-caveat)[\s>]"
    r"|\[Request interrupted)"
)
HUMAN_PROMPT_SOURCES = ("typed", "queued", "suggestion_accepted")


class ReadResult:
    def __init__(self, path):
        self.path = path
        self.session_id = os.path.splitext(os.path.basename(path))[0]
        self.turns = []
        self.records = 0
        self.kept = 0
        self.malformed_lines = 0
        self.oversized_lines = 0
        self.skipped_records = 0
        self.unreadable = False

    @property
    def stats(self):
        return {
            "records": self.records,
            "kept": self.kept,
            "malformed_lines": self.malformed_lines,
            "oversized_lines": self.oversized_lines,
            "skipped_records": self.skipped_records,
            "unreadable": self.unreadable,
        }


def discover(root=None):
    root = os.path.expanduser(root if root is not None else "~/.claude/projects")
    return sorted(glob.glob(os.path.join(glob.escape(root), "*", "*.jsonl")))


def _lines(f, counts):
    while True:
        line = f.readline(MAX_LINE_BYTES + 1)
        if not line:
            return
        if len(line) > MAX_LINE_BYTES and not line.endswith(b"\n"):
            counts["oversized"] += 1
            while True:
                rest = f.readline(MAX_LINE_BYTES)
                if not rest or rest.endswith(b"\n"):
                    break
            continue
        yield line


def _strip_reminders(text):
    text = _REMINDER_RE.sub("", text)
    return _REMINDER_OPEN_RE.sub("", text)


def _strip_user_markup(text):
    text = _strip_reminders(text)
    text = _LOCAL_RE.sub("", text)
    return _COMMAND_TAG_RE.sub("", text)


def _extract(content):
    if isinstance(content, str):
        return content, []
    if not isinstance(content, list):
        return "", []
    texts = []
    tools = []
    for block in content:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text" and isinstance(block.get("text"), str):
            texts.append(block["text"])
        elif kind in TOOL_BLOCKS and isinstance(block.get("name"), str):
            tools.append(block["name"])
    return "\n\n".join(texts), tools


def _str(value):
    return value if isinstance(value, str) else ""


def classify_origin(record, raw_text):
    """Return (origin, marked) for a user record.

    Order, first match wins; marked is False when no harness field decided:
    1. origin.kind (record level): "human" is human, any other kind is machine.
    2. Text that starts with a harness wrapper or an interrupt notice: machine, unmarked.
    3. turnOrigin (turn level): "human" is human, any other value is machine.
    4. promptSource: typed, queued and suggestion_accepted are human, any other value is machine.
    5. No field: human, unmarked. Transcripts from before the fields existed hold typed prompts.
    """
    origin = record.get("origin")
    if isinstance(origin, dict) and isinstance(origin.get("kind"), str):
        return ("human" if origin["kind"] == "human" else "machine"), True
    if _MACHINE_START_RE.match(_strip_reminders(raw_text)):
        return "machine", False
    turn_origin = record.get("turnOrigin")
    if isinstance(turn_origin, str):
        return ("human" if turn_origin == "human" else "machine"), True
    source = record.get("promptSource")
    if isinstance(source, str):
        return ("human" if source in HUMAN_PROMPT_SOURCES else "machine"), True
    return "human", False


def read(path):
    result = ReadResult(path)
    counts = {"oversized": 0}
    raw = []
    file_session = ""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            for line in _lines(f, counts):
                try:
                    record = json.loads(line.decode("utf-8"))
                except (ValueError, UnicodeDecodeError, RecursionError):
                    result.malformed_lines += 1
                    continue
                if not isinstance(record, dict):
                    result.malformed_lines += 1
                    continue
                kind = record.get("type")
                message = record.get("message")
                if kind not in ROLES or not isinstance(message, dict):
                    continue
                result.records += 1
                if message.get("role") != kind:
                    result.skipped_records += 1
                    continue
                if (
                    record.get("isSidechain") is True
                    or record.get("isMeta") is True
                    or record.get("isCompactSummary") is True
                ):
                    result.skipped_records += 1
                    continue
                if not file_session:
                    file_session = _str(record.get("sessionId"))
                text, tools = _extract(message.get("content"))
                origin, marked = classify_origin(record, text) if kind == "user" else (None, True)
                text = _strip_user_markup(text) if kind == "user" else _strip_reminders(text)
                raw.append((_str(record.get("cwd")), _str(record.get("timestamp")), kind, text, tools,
                            origin, marked))
    except OSError:
        result.unreadable = True
        return result
    result.oversized_lines = counts["oversized"]
    if result.records == 0 and size > FAIL_CLOSED_BYTES:
        result.unreadable = True
        return result
    if file_session:
        result.session_id = file_session
    for project, ts, role, text, tools, origin, marked in raw:
        turn = build_turn(result.session_id, project, ts, len(result.turns), role, text, tools,
                          origin, marked)
        if turn is not None:
            result.turns.append(turn)
    result.kept = len(result.turns)
    return result
