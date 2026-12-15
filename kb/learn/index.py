"""SQLite FTS5 index over normalized transcript turns."""
from __future__ import annotations

import datetime
import os
import sqlite3

SCHEMA_VERSION = "2"
DB_NAME = "index.db"

_SCHEMA = """
CREATE TABLE files(
  path TEXT PRIMARY KEY, size INT, mtime_ns INT, session_id TEXT, status TEXT,
  turns INT, malformed INT, oversized INT, skipped INT);
CREATE TABLE turns(
  rowid INTEGER PRIMARY KEY, path TEXT, session_id TEXT, project TEXT, ts TEXT,
  idx INT, role TEXT, origin TEXT, marked INT, tools TEXT, truncated INT, text TEXT);
CREATE INDEX turns_session ON turns(session_id, idx);
CREATE INDEX turns_path ON turns(path);
CREATE VIRTUAL TABLE turns_fts USING fts5(
  text, tools, content='turns', content_rowid='rowid', tokenize='porter unicode61');
CREATE TRIGGER turns_ai AFTER INSERT ON turns BEGIN
  INSERT INTO turns_fts(rowid, text, tools) VALUES (new.rowid, new.text, new.tools);
END;
CREATE TRIGGER turns_ad AFTER DELETE ON turns BEGIN
  INSERT INTO turns_fts(turns_fts, rowid, text, tools) VALUES ('delete', old.rowid, old.text, old.tools);
END;
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
"""

_DROP = """
DROP TRIGGER IF EXISTS turns_ai;
DROP TRIGGER IF EXISTS turns_ad;
DROP TABLE IF EXISTS turns_fts;
DROP TABLE IF EXISTS turns;
DROP TABLE IF EXISTS files;
DROP TABLE IF EXISTS meta;
"""


class IndexError_(Exception):
    pass


def check_fts5():
    """Raise IndexError_ when this interpreter's SQLite lacks FTS5."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
    except sqlite3.Error:
        raise IndexError_("SQLite FTS5 is not available")
    finally:
        conn.close()


def db_path(state_dir):
    return os.path.join(state_dir, DB_NAME)


def _touch_private(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    os.close(fd)
    os.chmod(path, 0o600)


def _schema_version(conn):
    try:
        row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


def stored_schema_version(state_dir):
    """Return the schema version stored in an existing index, or None (no index or unreadable)."""
    path = db_path(state_dir)
    if not os.path.isfile(path):
        return None
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        return _schema_version(conn)
    finally:
        conn.close()


def _create_schema(conn):
    conn.executescript(
        "BEGIN;" + _DROP + _SCHEMA
        + "INSERT INTO meta VALUES('schema_version', '" + SCHEMA_VERSION + "');COMMIT;"
    )


def open_for_index(state_dir, full=False):
    path = db_path(state_dir)
    if full:
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(path + suffix)
            except FileNotFoundError:
                pass
    _touch_private(path)
    conn = sqlite3.connect(path, isolation_level=None)
    if full or _schema_version(conn) != SCHEMA_VERSION:
        _create_schema(conn)
    return conn


def open_existing(state_dir):
    """Return a connection, or None when no index exists. Raises on a schema mismatch."""
    path = db_path(state_dir)
    if not os.path.isfile(path):
        return None
    conn = sqlite3.connect(path, isolation_level=None)
    if _schema_version(conn) != SCHEMA_VERSION:
        conn.close()
        raise IndexError_("index schema is outdated or unreadable: run 'kb-learn index' (add --full when the file is corrupt)")
    return conn


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _replace_file(conn, path, size, mtime_ns, result):
    conn.execute("BEGIN")
    try:
        conn.execute("DELETE FROM turns WHERE path=?", (path,))
        conn.execute("DELETE FROM files WHERE path=?", (path,))
        status = "unreadable" if result.unreadable else "ok"
        turns = [] if result.unreadable else result.turns
        conn.executemany(
            "INSERT INTO turns(path, session_id, project, ts, idx, role, origin, marked, tools,"
            " truncated, text) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [
                (path, t["session_id"], t["project"], t["ts"], t["idx"], t["role"], t["origin"],
                 1 if t["marked"] else 0, ", ".join(t["tools"]), 1 if t["truncated"] else 0, t["text"])
                for t in turns
            ],
        )
        conn.execute(
            "INSERT INTO files VALUES (?,?,?,?,?,?,?,?,?)",
            (path, size, mtime_ns, result.session_id, status, len(turns),
             result.malformed_lines, result.oversized_lines, result.skipped_records),
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def index(conn, reader, root, full=False):
    """Index changed files. Returns the per-run counts."""
    run = {"reindexed": 0, "unchanged": 0, "removed": 0}
    known = {
        row[0]: (row[1], row[2])
        for row in conn.execute("SELECT path, size, mtime_ns FROM files")
    }
    paths = reader.discover(root)
    for path in paths:
        try:
            st = os.stat(path)
            size, mtime_ns = st.st_size, st.st_mtime_ns
        except OSError:
            size, mtime_ns = -1, -1
        if not full and known.get(path) == (size, mtime_ns):
            run["unchanged"] += 1
            continue
        _replace_file(conn, path, size, mtime_ns, reader.read(path))
        run["reindexed"] += 1
    present = set(paths)
    for path in known:
        if path in present:
            continue
        conn.execute("BEGIN")
        conn.execute("DELETE FROM turns WHERE path=?", (path,))
        conn.execute("DELETE FROM files WHERE path=?", (path,))
        conn.execute("COMMIT")
        run["removed"] += 1
    conn.execute("INSERT OR REPLACE INTO meta VALUES('last_index_time', ?)", (_now(),))
    return run


def totals(conn):
    one = lambda sql: conn.execute(sql).fetchone()[0] or 0
    return {
        "files": one("SELECT COUNT(*) FROM files"),
        "sessions": one("SELECT COUNT(DISTINCT session_id) FROM turns"),
        "turns": one("SELECT COUNT(*) FROM turns"),
        "user_human": one("SELECT COUNT(*) FROM turns WHERE role='user' AND origin='human'"),
        "user_machine": one("SELECT COUNT(*) FROM turns WHERE role='user' AND origin='machine'"),
        "user_unmarked": one("SELECT COUNT(*) FROM turns WHERE role='user' AND marked=0"),
        "skipped_records": one("SELECT SUM(skipped) FROM files"),
        "unreadable": one("SELECT COUNT(*) FROM files WHERE status='unreadable'"),
        "malformed_lines": one("SELECT SUM(malformed) FROM files"),
        "oversized_lines": one("SELECT SUM(oversized) FROM files"),
    }


def unreadable_paths(conn):
    return [r[0] for r in conn.execute("SELECT path FROM files WHERE status='unreadable' ORDER BY path")]


def last_index_time(conn):
    row = conn.execute("SELECT value FROM meta WHERE key='last_index_time'").fetchone()
    return row[0] if row else ""
