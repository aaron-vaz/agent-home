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

def summarise(staged):
    record = staged.record
    return {
        "id": staged.id, "type": record["type"], "kind": record["kind"],
        "suggested_store": record["suggested_store"], "slug": record["slug"], "title": tidy(record["title"]),
        "leak_flag": record["leak_flag"], "dup_suspect": record["dup_suspect"],
        "dedupe_note": record["dedupe_note"],
    }


def list_proposals(state):
    """Returns (summaries, problems). problems are (label, reason) of staged files that are not valid."""
    items = scan_staged(state)
    good = [summarise(s) for s in items if s.problem is None]
    bad = [("%s" % (s.id or s.folder), s.problem) for s in items if s.problem is not None]
    return good, bad


def format_summary_line(item):
    flags = []
    if item["leak_flag"]:
        flags.append("leak_flag")
    if item["dup_suspect"]:
        flags.append("dup_suspect")
    if item["dedupe_note"]:
        flags.append("dedupe_note=" + item["dedupe_note"])
    return "%s  %s  %s  %s  %s  %s\n    %s" % (
        item["id"], item["type"], item["kind"], item["suggested_store"], item["slug"],
        ",".join(flags) if flags else "-", item["title"])


def format_show(staged):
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


def addition_text(record, date):
    return "\n## Addition (kb-learn, %s)\n\n**Why:** %s\n\n**How to apply:** %s\n" % (
        date, record["why"], record["how_to_apply"])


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

def require_tty():
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise Refusal("publishing needs a human at a terminal: a person must run this command, an agent cannot")


def confirm_slug(slug, what):
    """Ask for the slug on the terminal. Returns True only when the typed text equals it."""
    fd = sys.stdin.fileno()
    try:
        # Flush typeahead before the prompt is shown: flushing after it would also drop an answer typed at once.
        termios.tcflush(fd, termios.TCIFLUSH)
    except (OSError, ValueError, termios.error):
        return False
    sys.stdout.write("%s\nType the slug to confirm (%s): " % (what, slug))
    sys.stdout.flush()
    try:
        ready, _, _ = select.select([fd], [], [], CONFIRM_TIMEOUT_SECONDS)
    except (OSError, ValueError):
        return False
    if not ready:
        return False
    return sys.stdin.readline().strip() == slug


def public_checks(record, text):
    """The text checks a public write needs: the proposal's leak flag and a fresh scan of the final text."""
    if record["leak_flag"]:
        raise Refusal("the proposal is leak-flagged (%s): it stays private" % ", ".join(record["leak_reasons"]))
    scanner = review.make_leak_scanner()
    reasons = review.scan_reasons(scanner, [text] + text.split("\n"))
    if reasons:
        raise Refusal("a fresh leak scan of the text is not clean (%s): it stays private" % ", ".join(reasons))


def confirm_publish(slug, what):
    """A person at a terminal types the slug. Raises Refusal otherwise; writes nothing."""
    require_tty()
    if not confirm_slug(slug, what):
        raise Refusal("not confirmed: nothing written")


# ---------------------------------------------------------------- commands

def accept(state, kb_root, proposal_id, store_arg):
    """Returns the lines to print. Raises UsageError (exit 1) or a ReviewError (exit 2)."""
    with review.review_lock(state):
        staged = find_staged(state, proposal_id)
        record = staged.record
        decisions = review.load_decisions(state)
        if record["kind"] == "new":
            store = store_arg or "private"
            path = accept_new(kb_root, record, store)
        else:
            path, store = accept_update(kb_root, record, store_arg)
        slug = record["slug"] if record["kind"] == "new" else record["existing_slug"]
        try:
            decisions.append({"id": staged.id, "decision": "accepted", "time": review.now(), "store": store,
                              "slug": slug, "kind": record["kind"]})
            review.save_decisions(state, decisions)
            os.remove(staged.path)
            try:
                os.rmdir(os.path.dirname(staged.path))
            except OSError:
                pass
        except (OSError, review.ReviewError):
            raise Refusal("the entry was written to %s but the decision was not recorded: do not accept %s again"
                          % (tidy(path), staged.id))
    where = "public store, committed through the leak hook on push" if store == "public" else \
        "private store, commit and push it by hand"
    return ["written: " + path,
            "The KB change is not committed (%s). This command never runs git." % where]


def accept_new(kb_root, record, store):
    slug = record["slug"]
    if store == "public":
        require_tty()
    text = entry_text(record, provenance=(store == "private"))
    check_entry_text(text, record)
    if slug_exists(kb_root, slug):
        raise Refusal("an entry with this slug already exists: " + slug)
    final, mode = plan_new(kb_root, store, slug)
    if store == "public":
        public_checks(record, text)
        confirm_publish(slug, "Publish %s to the public store:\n%s" % (slug, tidy(record["description"])))
    write_new(final, text, mode)
    return final


def accept_update(kb_root, record, store_arg):
    slug = record["existing_slug"]
    path, store = find_existing(kb_root, slug)
    if store_arg is not None and store_arg != store:
        raise Refusal("the entry %s is in the %s store, not %s" % (slug, store, store_arg))
    check_inside(store_root(kb_root, store), path)
    addition = addition_text(record, today())
    if store == "public":
        if record["suggested_store"] != "public":
            raise Refusal("the proposal text is private: it is not appended to a public entry")
        require_tty()
        public_checks(record, addition)
        confirm_publish(slug, "Append to the public entry %s:\n%s" % (slug, tidy(record["description"])))
    write_update(path, addition.encode("utf-8"))
    return path, store


def reject(state, proposal_id, reason):
    with review.review_lock(state):
        staged = find_staged(state, proposal_id)
        record = staged.record
        cleaned = "".join(ch for ch in tidy(reason or "") if unicodedata.category(ch) not in review.FORBIDDEN_CATEGORIES)
        rejected = review.load_rejected(state)
        rejected.append({"id": staged.id, "slug": record["slug"],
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
    return ["rejected: " + staged.id]
