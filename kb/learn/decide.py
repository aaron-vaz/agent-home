"""Review step: staged proposals become KB entries only through this module.

A staged file holds text a model wrote after reading untrusted transcripts, and a person can edit the
file by hand, so every read validates it again as data: exact keys, the proposal schema, and a path that is
built only from a validated slug and checked against the store with realpath. Nothing here runs git.
"""
from __future__ import annotations

import collections
import datetime
import json
import os
import re
import secrets
import select
import stat
import sys
import tempfile
import termios
import unicodedata

import judge
import review
from normalize import clean_text

MAX_STAGED_BYTES = 65536
CONFIRM_TIMEOUT_SECONDS = 300
FILE_RE = re.compile(r"[1-9][0-9]*\.json")
TIME_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
STAGED_KEYS = frozenset(review.PROPOSAL_KEYS) | frozenset((
    "kind", "existing_slug", "existing_store", "dup_suspect", "dedupe_note", "leak_flag", "leak_reasons",
    "session_id", "model", "created_at"))
LEAK_REASONS = ("pattern", "non-ascii", "no-private-patterns")
DEDUPE_NOTES = (None, "description_overlap", "existing_slug_unverified")
STORE_DIRS = {"public": "entries", "private": "private"}


class UsageError(Exception):
    """Unknown or ambiguous id. Exit 1. The message is safe to print."""


class Refusal(review.ReviewError):
    """A refusal or a write problem. Exit 2. The message is safe to print."""


class Invalid(Exception):
    pass


Staged = collections.namedtuple("Staged", "id folder number path record problem")


def tidy(value):
    """One line, no control characters: safe to print."""
    return re.sub(r"[\r\n\t]+", " ", clean_text(str(value)))


def today():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- staged files

def validate_staged(record, folder):
    """Returns the proposal dict, or raises Invalid. The message holds no file text."""
    if not isinstance(record, dict) or set(record) != STAGED_KEYS:
        raise Invalid("missing or unknown keys")
    evidence = record["evidence"]
    if not isinstance(evidence, list):
        raise Invalid("evidence is not a list")
    pairs = []
    for item in evidence:
        if not isinstance(item, dict) or set(item) != {"turn", "idx", "quote"}:
            raise Invalid("malformed evidence")
        idx = item["idx"]
        if isinstance(idx, bool) or not isinstance(idx, int) or idx < 0:
            raise Invalid("malformed evidence")
        pairs.append({"turn": item["turn"], "quote": item["quote"]})
    base = {key: record[key] for key in review.PROPOSAL_KEYS}
    base["evidence"] = pairs
    try:
        proposal = review.parse_proposals(json.dumps([base]))[0]
    except review.SchemaError as exc:
        raise Invalid(str(exc))
    proposal["evidence"] = [{"turn": p["turn"], "idx": e["idx"], "quote": p["quote"]}
                            for p, e in zip(pairs, evidence)]
    kind = record["kind"]
    existing_slug, existing_store = record["existing_slug"], record["existing_store"]
    if kind == "new":
        if existing_slug is not None or existing_store is not None:
            raise Invalid("a new proposal names an existing entry")
    elif kind == "update":
        if not isinstance(existing_slug, str) or not review.SLUG_RE.fullmatch(existing_slug):
            raise Invalid("invalid existing_slug")
        if existing_store not in review.STORES:
            raise Invalid("invalid existing_store")
    else:
        raise Invalid("unknown kind")
    reasons = record["leak_reasons"]
    if (not isinstance(reasons, list) or any(r not in LEAK_REASONS for r in reasons)
            or len(set(reasons)) != len(reasons) or not isinstance(record["leak_flag"], bool)
            or record["leak_flag"] != bool(reasons)):
        raise Invalid("invalid leak flag")
    if not isinstance(record["dup_suspect"], bool) or record["dedupe_note"] not in DEDUPE_NOTES:
        raise Invalid("invalid dedupe fields")
    model = record["model"]
    if record["session_id"] != folder or not isinstance(model, str) or not review.MODEL_RE.fullmatch(model):
        raise Invalid("invalid session or model")
    created = record["created_at"]
    if not isinstance(created, str) or not TIME_RE.fullmatch(created):
        raise Invalid("invalid created_at")
    for key in ("kind", "existing_slug", "existing_store", "dup_suspect", "dedupe_note", "leak_flag",
                "leak_reasons", "session_id", "model", "created_at"):
        proposal[key] = record[key]
    return proposal


def read_staged_file(path):
    try:
        info = os.lstat(path)
    except OSError:
        raise Invalid("unreadable")
    if not stat.S_ISREG(info.st_mode):
        raise Invalid("not a regular file")
    if info.st_size > MAX_STAGED_BYTES:
        raise Invalid("file too large")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as fh:
            raw = fh.read(MAX_STAGED_BYTES + 1)
        return json.loads(raw.decode("utf-8"), object_pairs_hook=review._pairs, parse_constant=review._no_constant)
    except (OSError, ValueError):
        raise Invalid("not valid JSON")


def scan_staged(state):
    """Every staged file as a Staged tuple; an invalid one has record None and a problem."""
    root = review.proposals_root(state)
    try:
        folders = sorted(os.listdir(root))
    except FileNotFoundError:
        return []
    except OSError:
        raise Refusal("proposals folder unreadable: " + root)
    found = []
    for folder in folders:
        if folder.startswith("."):
            continue
        base = os.path.join(root, folder)
        if not review.SESSION_DIR_RE.fullmatch(folder) or ".." in folder:
            found.append(Staged(None, tidy(folder), None, base, None, "unsafe folder name"))
            continue
        try:
            info = os.lstat(base)
            names = sorted(os.listdir(base)) if stat.S_ISDIR(info.st_mode) else None
        except OSError:
            names = None
        if names is None:
            found.append(Staged(None, folder, None, base, None, "folder is not a plain directory"))
            continue
        for name in names:
            if not name.endswith(".json"):
                continue
            path = os.path.join(base, name)
            if not FILE_RE.fullmatch(name):
                found.append(Staged(None, folder, None, path, None, "unexpected file name " + tidy(name)))
                continue
            number = int(name[:-5])
            staged_id = "%s-%d" % (folder[:8], number)
            try:
                record = validate_staged(read_staged_file(path), folder)
                found.append(Staged(staged_id, folder, number, path, record, None))
            except Invalid as exc:
                found.append(Staged(staged_id, folder, number, path, None, str(exc)))
    return found


def find_staged(state, proposal_id):
    """The one valid staged proposal with this id. UsageError when unknown or ambiguous, Refusal when invalid."""
    matches = [s for s in scan_staged(state) if s.id is not None and s.id == proposal_id]
    label = tidy(proposal_id)[:40]
    if not matches:
        raise UsageError("no pending proposal with id: " + label)
    if len(matches) > 1:
        raise UsageError("ambiguous id, two sessions share the first 8 characters: " + label)
    staged = matches[0]
    if staged.problem:
        raise Refusal("staged file for %s is invalid (%s): fix or delete it by hand" % (staged.id, staged.problem))
    return staged


# ---------------------------------------------------------------- list and show

JUDGMENTS_LABEL = "judgments.json"
JudgeGate = collections.namedtuple("JudgeGate", "leak problem invalid_record", defaults=(False,))


def read_judgments(state, quiet=False):
    """(records, problem). A judgments.json that cannot be read gives ({}, message): display fails open, and the
    public accept gate fails closed on the message. quiet drops the warning about ignored invalid records."""
    records, _, problem = read_judgments_checked(state, quiet)
    return records, problem


def read_judgments_checked(state, quiet=False):
    """(records, invalid leak records, problem). The second dict holds the records that fail the judgment rules but
    say leak: the public accept gate counts them (judge.load_judgments_checked)."""
    try:
        records, tainted = judge.load_judgments_checked(state, quiet)
    except review.ReviewError as exc:
        return {}, {}, tidy(exc)
    return records, tainted, None


def ambiguous_ids(items):
    """Ids that two staged proposals share (two sessions with the same first 8 characters). They share one
    judgments key, so no judgment is ever read or written for them."""
    counts = collections.Counter(s.id for s in items if s.id is not None)
    return frozenset(item for item, number in counts.items() if number > 1)


def judgment_of(judgments, staged, ambiguous=frozenset()):
    """The current judgment record of a valid staged proposal, or None (none yet, stale, or an ambiguous id)."""
    if staged.record is None or staged.id in ambiguous:
        return None
    return judge.fresh_record(judgments, staged.id, staged.record["created_at"])


def verdict_of(rec):
    return judge.UNJUDGED if rec is None else rec["verdict"]


def count_judgments(state, quiet=False):
    """(judged, unjudged, filtered) over the valid staged proposals. A drop counts as judged and as filtered."""
    items = scan_staged(state)
    judgments, _ = read_judgments(state, quiet)
    ambiguous = ambiguous_ids(items)
    judged = unjudged = filtered = 0
    for staged in items:
        if staged.problem is not None:
            continue
        verdict = verdict_of(judgment_of(judgments, staged, ambiguous))
        if verdict == judge.UNJUDGED:
            unjudged += 1
            continue
        judged += 1
        filtered += verdict == "drop"
    return judged, unjudged, filtered


def count_filtered(state):
    return count_judgments(state, True)[2]


def summarise(staged, rec=None):
    record = staged.record
    return {
        "id": staged.id, "type": record["type"], "kind": record["kind"],
        "suggested_store": record["suggested_store"], "slug": record["slug"], "title": tidy(record["title"]),
        "leak_flag": record["leak_flag"], "dup_suspect": record["dup_suspect"],
        "dedupe_note": record["dedupe_note"], "verdict": verdict_of(rec),
        "reason": safe_line(rec["reason"]) if rec is not None and rec["reason"] else None,
        "ref_slug": safe_line(rec["ref_slug"]) if rec is not None and rec["ref_slug"] else None,
        "judge_leak": bool(rec is not None and rec["leak"]),
    }


def list_proposals(state):
    """Returns (summaries, problems). problems are (label, reason) of staged files that are not valid, and of a
    judgments.json that cannot be read (label JUDGMENTS_LABEL; every proposal then counts as unjudged)."""
    items = scan_staged(state)
    judgments, problem = read_judgments(state)
    ambiguous = ambiguous_ids(items)
    good = [summarise(s, judgment_of(judgments, s, ambiguous)) for s in items if s.problem is None]
    bad = [("%s" % (s.id or s.folder), s.problem) for s in items if s.problem is not None]
    if problem is not None:
        bad.append((JUDGMENTS_LABEL, problem))
    return good, bad


def format_summary_line(item):
    flags = []
    if item["leak_flag"]:
        flags.append("leak_flag")
    if item["judge_leak"]:
        flags.append("judge_leak")
    if item["dup_suspect"]:
        flags.append("dup_suspect")
    if item["dedupe_note"]:
        flags.append("dedupe_note=" + item["dedupe_note"])
    return "%s  %s  %s  %s  %s  %s  %s\n    %s" % (
        item["id"], item["verdict"], item["type"], item["kind"], item["suggested_store"], item["slug"],
        ",".join(flags) if flags else "-", item["title"])


def format_filtered_line(item):
    return "%s  drop  %s  %s  %s\n    %s" % (
        item["id"], item["reason"] or "-", item["ref_slug"] or "-", item["slug"], item["title"])


def judgment_lines(state, staged):
    """The judgment part of review show: every judge-written field goes through safe_line."""
    judgments, problem = read_judgments(state)
    if problem is not None:
        return ["judgment: unavailable (%s)" % safe_line(problem)]
    raw = judgments.get(staged.id)
    if raw is not None and raw["created_at"] != staged.record["created_at"]:
        return ["judgment: stale (proposal restaged)"]
    if raw is None:
        return ["judgment: none"]
    if raw["verdict"] == judge.UNJUDGED:
        return ["judgment: unjudged (%d attempts)" % raw["attempts"]]
    lines = [
        "judgment: " + safe_line(raw["verdict"]),
        "judgment reason: " + safe_line(raw["reason"]),
        "judgment ref_slug: " + (safe_line(raw["ref_slug"]) if raw["ref_slug"] else "-"),
        "judgment note: " + safe_line(raw["note"]),
        "judgment confidence: " + safe_line(raw["confidence"]),
        "judgment leak: %s%s" % (str(raw["leak"]).lower(), " (blocks public accept)" if raw["leak"] else ""),
        "judgment model: " + safe_line(raw["model"]),
        "judgment judged_at: " + safe_line(raw["judged_at"]),
    ]
    revision = raw["revision"]
    if revision is None:
        lines.append("judgment revision: -")
    else:
        lines.append("judgment revision (review accept --revision applies it):")
        for key in judge.REVISION_KEYS:
            lines.append("  %s: %s" % (key, safe_line(revision[key])))
    return lines


def format_show(staged, extra=()):
    record = staged.record
    lines = [
        "id: " + staged.id,
        "type: " + record["type"],
        "kind: " + record["kind"],
    ]
    if record["kind"] == "update":
        lines.append("existing entry: %s (%s store when proposed)" % (record["existing_slug"], record["existing_store"]))
    lines += [
        "suggested store: " + record["suggested_store"],
        "slug: " + record["slug"],
        "title: " + tidy(record["title"]),
        "description: " + tidy(record["description"]),
        "leak_flag: %s%s" % (str(record["leak_flag"]).lower(),
                              " (" + ", ".join(record["leak_reasons"]) + ")" if record["leak_reasons"] else ""),
        "dup_suspect: " + str(record["dup_suspect"]).lower(),
        "dedupe_note: " + str(record["dedupe_note"]),
        "session: " + record["session_id"],
        "model: " + record["model"],
        "created: " + record["created_at"],
    ]
    lines += list(extra)
    lines += [
        "",
        "why:",
        clean_text(record["why"]),
        "",
        "how to apply:",
        clean_text(record["how_to_apply"]),
        "",
        "evidence:",
    ]
    for item in record["evidence"]:
        lines.append("  turn %d (idx %d): %s" % (item["turn"], item["idx"], tidy(item["quote"])))
    return "\n".join(lines)


# ---------------------------------------------------------------- entry text

def entry_text(record, provenance):
    lines = [
        "---",
        "name: " + record["slug"],
        'description: "%s"' % record["description"],
        "type: " + record["type"],
        "tags: [kb-learn]",
        "status: active",
        "---",
        "",
        "**Why:** " + record["why"],
        "",
        "**How to apply:** " + record["how_to_apply"],
    ]
    if provenance:
        lines += ["", "Source: kb-learn proposal, session " + record["session_id"][:8]]
    return "\n".join(lines) + "\n"


ADDITION_HEAD = "\n## Addition (kb-learn, "
DATE_PATTERN = "[0-9]{4}-[0-9]{2}-[0-9]{2}"


def addition_tail(record):
    return ")\n\n**Why:** %s\n\n**How to apply:** %s\n" % (record["why"], record["how_to_apply"])


def addition_text(record, date):
    return ADDITION_HEAD + date + addition_tail(record)


def already_added(path, record):
    """True when the entry already holds this proposal's addition block, whatever the date of the block."""
    pattern = re.compile((re.escape(ADDITION_HEAD) + DATE_PATTERN + re.escape(addition_tail(record))).encode("utf-8"))
    try:
        with open(path, "rb") as fh:
            return pattern.search(fh.read()) is not None
    except OSError as exc:
        raise Refusal("cannot read the entry: " + tidy(exc.strerror))


def kbentry_module():
    if review.KB_DIR not in sys.path:
        sys.path.append(review.KB_DIR)
    import kbentry
    return kbentry


def check_entry_text(text, record):
    """The entry writer's validator: the text must parse through kbentry with exactly the expected fields."""
    kbentry = kbentry_module()
    try:
        with tempfile.TemporaryDirectory(prefix="kb-learn-entry-") as tmp:
            probe = os.path.join(tmp, record["slug"] + ".md")
            with open(probe, "w", encoding="utf-8") as fh:
                fh.write(text)
            entry = kbentry.parse_entry(probe)
    except (kbentry.EntryError, OSError):
        raise Refusal("the entry text does not parse as a KB entry")
    if (entry.name != record["slug"] or entry.description != record["description"] or entry.type != record["type"]
            or set(entry.meta) != {"name", "description", "type", "tags", "status"}):
        raise Refusal("the entry text does not parse to the proposed fields")


# ---------------------------------------------------------------- paths

def store_root(kb_root, store):
    return os.path.join(kb_root, STORE_DIRS[store])


def check_store_roots(kb_root):
    """Refuse when one store folder is, or lies inside, the other: a private write would land in the public store.

    A private store that is a symlink to a folder elsewhere is fine.
    """
    public = os.path.realpath(store_root(kb_root, "public"))
    private = os.path.realpath(store_root(kb_root, "private"))
    if public == private or private.startswith(public + os.sep) or public.startswith(private + os.sep):
        raise Refusal("the public and private store folders overlap: refusing to write")


def check_inside(root, path):
    """Refuse a path that is not a plain descendant of the store: no symlink below the store, realpath inside it."""
    real_root = os.path.realpath(root)
    relative = os.path.relpath(path, root)
    if relative.startswith(os.pardir):
        raise Refusal("path is outside the store")
    current = root
    for part in relative.split(os.sep):
        current = os.path.join(current, part)
        if os.path.islink(current):
            raise Refusal("a symlink on the path to the entry: " + tidy(current))
    if os.path.realpath(path) != os.path.join(real_root, relative):
        raise Refusal("path does not resolve inside the store")


def slug_exists(kb_root, slug):
    kbentry = kbentry_module()
    for store in STORE_DIRS:
        for archived in (False, True):
            for directory in kbentry.store_dirs(store_root(kb_root, store), archived):
                if os.path.lexists(os.path.join(directory, slug + ".md")):
                    return True
    return False


def store_file_mode(root, fallback):
    """The mode of the store's other entries: the first *.md in rules/, else the fallback."""
    rules = os.path.join(root, "rules")
    try:
        for name in sorted(os.listdir(rules)):
            path = os.path.join(rules, name)
            if name.endswith(".md") and os.path.isfile(path) and not os.path.islink(path):
                return stat.S_IMODE(os.stat(path).st_mode) & 0o666
    except OSError:
        pass
    return fallback


def plan_new(kb_root, store, slug):
    """Returns (final path, mode) after the path checks. Writes nothing."""
    root = store_root(kb_root, store)
    if not os.path.isdir(root):
        raise Refusal("%s store folder is missing: %s" % (store, root))
    rules = os.path.join(root, "rules")
    if os.path.lexists(rules) and not os.path.isdir(rules) and not os.path.islink(rules):
        raise Refusal("rules is not a folder")
    final = os.path.join(rules, slug + ".md")
    check_inside(root, final)
    return final, store_file_mode(root, 0o644 if store == "public" else 0o600)


def write_new(final, text, mode):
    """Write beside, then link into place: never replaces an existing file. Creates rules/ when it is missing."""
    folder = os.path.dirname(final)
    tmp = os.path.join(folder, ".kb-learn-%s.tmp" % secrets.token_hex(6))
    try:
        if not os.path.lexists(folder):
            os.mkdir(folder, stat.S_IMODE(os.stat(os.path.dirname(folder)).st_mode))
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            os.fchmod(fh.fileno(), mode)
        try:
            os.link(tmp, final)
        except FileExistsError:
            raise Refusal("an entry with this slug appeared meanwhile")
    except OSError as exc:
        raise Refusal("cannot write the entry: " + tidy(exc.strerror))
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)


def find_existing(kb_root, slug):
    """Returns (path, store) of the one live entry with this slug, found by the KB scan."""
    kbentry = kbentry_module()
    found = []
    for item, store, archived in kbentry.iter_corpus(kb_root):
        if archived:
            continue
        path = item.path
        if os.path.basename(path) == slug + ".md":
            found.append((path, store, isinstance(item, Exception)))
    if not found:
        raise Refusal("the existing entry is missing: " + slug)
    if len(found) > 1:
        raise Refusal("more than one live entry has the slug: " + slug)
    path, store, broken = found[0]
    if broken:
        raise Refusal("the existing entry does not parse: " + slug)
    return path, store


def append_text(original, addition):
    return original + (b"" if original.endswith(b"\n") else b"\n") + addition


def check_append_only(original, current, updated, addition):
    """The file is still what was read, and the new bytes are the old bytes plus the addition."""
    if current != original:
        raise Refusal("the entry changed while it was being updated: nothing written")
    if not updated.startswith(original) or not updated.endswith(addition) or len(updated) > len(original) + len(addition) + 1:
        raise Refusal("the update would change existing text: nothing written")


def write_update(path, addition):
    try:
        info = os.stat(path)
        with open(path, "rb") as fh:
            original = fh.read()
        updated = append_text(original, addition)
        tmp = os.path.join(os.path.dirname(path), ".kb-learn-%s.tmp" % secrets.token_hex(6))
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(updated)
                os.fchmod(fh.fileno(), stat.S_IMODE(info.st_mode))
            with open(path, "rb") as fh:
                current = fh.read()
            check_append_only(original, current, updated, addition)
            os.replace(tmp, path)
        finally:
            if os.path.lexists(tmp):
                os.remove(tmp)
    except OSError as exc:
        raise Refusal("cannot update the entry: " + tidy(exc.strerror))


# ---------------------------------------------------------------- publishing gate

def has_terminal():
    return sys.stdin.isatty() and sys.stdout.isatty()


def require_tty():
    if not has_terminal():
        raise Refusal("publishing needs a human at a terminal: a run without a terminal cannot publish "
                      "(a human at a pty is the intended gate, and an agent must never script it)")


def confirm_yes(what, question="Publish to the PUBLIC store?", answers=("y", "Y")):
    """Ask y/N on the terminal. Returns True only when the answer is in answers (default y or Y); empty, EOF, a
    timeout and any other text return False (the default is No). what is shown first when it is not empty."""
    fd = sys.stdin.fileno()
    try:
        # Flush typeahead before the prompt is shown: flushing after it would also drop an answer typed at once.
        termios.tcflush(fd, termios.TCIFLUSH)
    except (OSError, ValueError, termios.error):
        return False
    sys.stdout.write("%s%s [y/N] " % (what + "\n" if what else "", question))
    sys.stdout.flush()
    try:
        ready, _, _ = select.select([fd], [], [], CONFIRM_TIMEOUT_SECONDS)
    except (OSError, ValueError):
        return False
    if not ready:
        return False
    return sys.stdin.readline().strip() in answers


def public_checks(record, text, gate):
    """The text checks a public write needs: the reviewer's leak flag, the judge's leak flag (gate) and a fresh scan
    of the final text. A judgments.json that cannot be read fails closed: the judge's flag cannot be checked."""
    if gate.problem is not None:
        raise Refusal("judgments.json is unreadable (%s): the judge's leak flag cannot be checked, so it stays private"
                      % gate.problem)
    if record["leak_flag"] or gate.leak or gate.invalid_record:
        reasons = list(record["leak_reasons"]) + (["judge"] if gate.leak else []) \
            + (["invalid judgment record says leak"] if gate.invalid_record else [])
        raise Refusal("the proposal is leak-flagged (%s): it stays private" % ", ".join(reasons))
    scanner = review.make_leak_scanner()
    reasons = review.scan_reasons(scanner, [text] + text.split("\n"))
    if reasons:
        raise Refusal("a fresh leak scan of the text is not clean (%s): it stays private" % ", ".join(reasons))


def confirm_publish(what):
    """A person at a terminal answers y. Raises Refusal without a terminal and UsageError (exit 1) on any other
    answer; writes nothing."""
    require_tty()
    if not confirm_yes(what):
        raise UsageError("not confirmed: nothing written")


# ---------------------------------------------------------------- commands

def apply_revision(record, rec, problem):
    """The proposal with the judge's stored revision text, validated again as a proposal. Raises Refusal when there is
    none or it does not pass; nothing has been written by then."""
    if problem is not None:
        raise Refusal("judgments.json is unreadable (%s): no revision to apply, nothing written" % problem)
    if rec is None or rec["verdict"] != "revise" or rec["revision"] is None:
        raise Refusal("no stored revision for this proposal: nothing written")
    try:
        revised = judge.validate_revision(rec["revision"], record)
    except judge.JudgeFailure:
        raise Refusal("the stored revision does not pass the proposal checks: nothing written")
    merged = dict(record)
    merged.update(revised)
    return merged


def prune_judgments(state):
    """Drop the judgments of proposals that are no longer staged (accepted or rejected). Best effort, under the
    caller's review lock: a failure here never turns a finished accept or reject into an error."""
    try:
        judge.prune_judgments(state, frozenset(s.id for s in scan_staged(state) if s.id is not None))
    except (review.ReviewError, OSError):
        pass


def accept(state, kb_root, proposal_id, store_arg, use_revision=False):
    """Returns the lines to print. Raises UsageError (exit 1) or a ReviewError (exit 2)."""
    with review.review_lock(state):
        staged = find_staged(state, proposal_id)
        record = staged.record
        decisions = review.load_decisions(state)
        if any(d["id"] == staged.id and d.get("created_at") == record["created_at"] for d in decisions):
            try:
                remove_staged(staged)
            except OSError:
                raise Refusal("%s is already accepted and recorded, but the staged file could not be removed: "
                              "remove it by hand" % staged.id)
            prune_judgments(state)
            return ["already accepted: %s is recorded in decisions.json" % staged.id,
                    "Removed the leftover staged file. Nothing was written to the KB."]
        check_store_roots(kb_root)
        judgments, tainted, problem = read_judgments_checked(state)
        rec = judgment_of(judgments, staged)
        invalid = staged.id in tainted and judge.taints(tainted[staged.id], record["created_at"])
        applied = []
        if use_revision:
            record = apply_revision(record, rec, problem)
            applied = ["applied the stored revision of the judge"]
        gate = JudgeGate(bool(rec is not None and rec["leak"]), problem, invalid)
        if record["kind"] == "new":
            store = store_arg or "private"
            path = accept_new(kb_root, record, store, gate)
        else:
            path, store = accept_update(kb_root, record, store_arg, gate)
        slug = record["slug"] if record["kind"] == "new" else record["existing_slug"]
        # Order matters for a retry: the KB write, then the decision record, then the staged file.
        try:
            decisions.append({"id": staged.id, "decision": "accepted", "time": review.now(), "store": store,
                              "slug": slug, "kind": record["kind"], "created_at": record["created_at"]})
            review.save_decisions(state, decisions)
        except (OSError, review.ReviewError):
            raise Refusal("the entry was written to %s but the decision was not recorded: do not accept %s again"
                          % (tidy(path), staged.id))
        try:
            remove_staged(staged)
        except OSError:
            raise Refusal("the entry was written to %s and the decision IS recorded, but the staged file could not "
                          "be removed: remove it by hand (accept %s again only clears it)" % (tidy(path), staged.id))
        prune_judgments(state)
    where = "public store, committed through the leak hook on push" if store == "public" else \
        "private store, commit and push it by hand"
    return applied + ["written: " + path,
            "The KB change is not committed (%s). This command never runs git." % where]


def remove_staged(staged):
    os.remove(staged.path)
    try:
        os.rmdir(os.path.dirname(staged.path))
    except OSError:
        pass


def accept_new(kb_root, record, store, gate):
    slug = record["slug"]
    if store == "public":
        require_tty()
    text = entry_text(record, provenance=(store == "private"))
    check_entry_text(text, record)
    if slug_exists(kb_root, slug):
        raise Refusal("an entry with this slug already exists: " + slug)
    final, mode = plan_new(kb_root, store, slug)
    if store == "public":
        public_checks(record, text, gate)
        confirm_publish("Publish %s to the public store.\nTarget: %s\nThe full entry text:\n%s"
                        % (slug, final, clean_text(text)))
    write_new(final, text, mode)
    return final


def accept_update(kb_root, record, store_arg, gate):
    slug = record["existing_slug"]
    path, store = find_existing(kb_root, slug)
    if store_arg is not None and store_arg != store:
        raise Refusal("the entry %s is in the %s store, not %s" % (slug, store, store_arg))
    check_inside(store_root(kb_root, store), path)
    if already_added(path, record):
        raise Refusal("the entry %s already holds this addition (an earlier accept was cut short?): nothing written; "
                      "reject the proposal to clear it" % slug)
    addition = addition_text(record, today())
    if store == "public":
        if record["suggested_store"] != "public":
            raise Refusal("the proposal text is private: it is not appended to a public entry")
        require_tty()
        public_checks(record, addition, gate)
        confirm_publish("Append to the public entry %s.\nTarget: %s\nThe full addition:\n%s"
                        % (slug, path, clean_text(addition)))
    write_update(path, addition.encode("utf-8"))
    return path, store


def reject(state, proposal_id, reason):
    with review.review_lock(state):
        staged = find_staged(state, proposal_id)
        record = staged.record
        cleaned = "".join(ch for ch in tidy(reason or "") if unicodedata.category(ch) not in review.FORBIDDEN_CATEGORIES)
        rejected = review.load_rejected(state)
        # A rejected update blocks only its description: its slug is the existing rule's, and later updates must pass.
        rejected.append({"id": staged.id, "slug": record["slug"] if record["kind"] == "new" else "",
                         "description_sha256": review.description_hash(record["description"]),
                         "reason": cleaned[:review.MAX_REASON], "time": review.now()})
        review.save_rejected(state, rejected)
        try:
            os.remove(staged.path)
            try:
                os.rmdir(os.path.dirname(staged.path))
            except OSError:
                pass
        except OSError:
            raise Refusal("the rejection was recorded but the staged file was not removed: " + staged.id)
        prune_judgments(state)
    return ["rejected: " + staged.id]


def safe_line(value):
    return "".join(ch for ch in tidy(value) if unicodedata.category(ch) not in review.FORBIDDEN_CATEGORIES)


def format_rejected_line(record):
    what = safe_line(record["slug"]) if record["slug"] else "description sha256:" + safe_line(record["description_sha256"])[:12]
    return "%s  %s  %s  %s" % (safe_line(record["id"]), what, safe_line(record["time"])[:10],
                               safe_line(record["reason"]) or "-")


def forget(state, reject_id, time_text=None):
    """Remove one rejected record, so propose can bring the idea back."""
    with review.review_lock(state):
        rejected = review.load_rejected(state)
        matches = [r for r in rejected if r["id"] == reject_id and (time_text is None or r["time"] == time_text)]
        label = safe_line(reject_id)[:40]
        if not matches:
            raise UsageError("no rejected record with id: " + label)
        if len(matches) > 1:
            raise UsageError("%d rejected records share the id %s: add --time with one of: %s"
                             % (len(matches), label, ", ".join(safe_line(r["time"]) for r in matches)))
        rejected.remove(matches[0])
        review.save_rejected(state, rejected)
    return ["forgotten: " + label]
