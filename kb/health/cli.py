"""kb/mnemosyne: health status, snapshot and report. Python 3.9 stdlib only."""
import argparse
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
import kb_events  # noqa: E402
from health import health  # noqa: E402

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

OPEN_TIMEOUT_S = 10


def _write(snapshot, environ):
    """Write health.json. Returns the path, or None when refused or failed."""
    try:
        return health.write_snapshot(snapshot, environ)
    except OSError:
        return None


def _status(args, environ):
    if args.line:
        snapshot = health.load_snapshot(environ)
        line = health.format_line(snapshot) if snapshot else ""
        if line:
            print(line)
        return 0
    snapshot = health.collect(environ)
    if _write(snapshot, environ) is None:
        print("mnemosyne: could not write health.json", file=sys.stderr)
    if args.json:
        print(json.dumps(snapshot, indent=2, sort_keys=True))
        return 0
    if args.check:
        print(health.format_text(snapshot).split("\n", 1)[0])
        return {"warn": 1, "bad": 2}.get(snapshot.get("level"), 0)
    print(health.format_text(snapshot))
    return 0


def _lock(environ):
    """Open and lock <monitor>/health.lock without blocking. Returns the fd, -1 when held, None when refused."""
    directory = health.monitor_dir(environ)
    if kb_events._inside_clone(os.path.join(directory, "health.lock")) or fcntl is None:
        return None
    old_umask = os.umask(0o077)
    try:
        kb_events._make_dirs(directory)
        fd = os.open(os.path.join(directory, "health.lock"), os.O_WRONLY | os.O_CREAT, 0o600)
    finally:
        os.umask(old_umask)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return -1
    return fd


def _snapshot(args, environ):
    try:
        fd = _lock(environ)
    except OSError:
        return 1
    if fd is None:
        return 1
    if fd < 0:
        return 0
    try:
        kb_events.rotate(environ=environ)
        if args.if_stale:
            age = health.snapshot_age_seconds(health.load_snapshot(environ) or {})
            if age is not None and 0 <= age < health.SNAPSHOT_MAX_AGE_S:
                return 0
        snapshot = health.collect(environ)
        if _write(snapshot, environ) is None:
            return 1
        _write_report(snapshot, environ)
        return 0
    finally:
        os.close(fd)


def _selftest(environ):
    ok, ms = health.selftest(environ)
    print("selftest: ok %d ms" % ms if ok else "selftest: failed")
    return 0 if ok else 1


def choose_opener(path, platform, environ):
    """The argv that opens the report, or None when there is no way to open it."""
    if platform == "darwin":
        name = "open"
    elif (environ.get("DISPLAY") or environ.get("WAYLAND_DISPLAY")):
        name = "xdg-open"
    else:
        return None
    program = shutil.which(name, path=environ.get("PATH", os.defpath))
    return [program, path] if program else None


def _write_report(snapshot, environ):
    """Render the snapshot and write report.html. Returns (path, None) or (None, the error message)."""
    try:
        from health import html
        text = html.render(snapshot)
    except Exception:
        return None, "mnemosyne: could not render the report"
    try:
        path = health.write_private_file("report.html", text, environ)
    except OSError:
        path = None
    if path is None:
        return None, "mnemosyne: could not write report.html"
    return path, None


def _report(args, environ):
    snapshot = health.collect(environ)
    if _write(snapshot, environ) is None:
        print("mnemosyne: could not write health.json", file=sys.stderr)
        return 1
    path, error = _write_report(snapshot, environ)
    if error:
        print(error, file=sys.stderr)
        return 1
    print(path)
    if args.open:
        argv = choose_opener(path, sys.platform, environ)
        if argv:
            try:
                subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=OPEN_TIMEOUT_S, env=dict(environ), check=False)
            except (OSError, subprocess.SubprocessError):
                print("mnemosyne: could not open the report", file=sys.stderr)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="mnemosyne", description="Mnemosyne health monitor.")
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="collect and print the health status")
    group = status.add_mutually_exclusive_group()
    group.add_argument("--json", action="store_true", help="print the snapshot as JSON")
    group.add_argument("--check", action="store_true", help="print the header only; exit 0 ok, 1 warn, 2 bad")
    group.add_argument("--line", action="store_true", help="print one line from the cached snapshot when warn or bad")
    snapshot = commands.add_parser("snapshot", help="refresh health.json and report.html (non-blocking, locked)")
    snapshot.add_argument("--if-stale", action="store_true", help="skip when the cached snapshot is fresh")
    commands.add_parser("selftest", help="run the SessionStart hook self-test")
    report = commands.add_parser("report", help="write the HTML report and print its path")
    report.add_argument("--open", action="store_true", help="open the report in the default viewer")
    return parser


def main(argv=None, environ=None):
    environ = os.environ if environ is None else environ
    args = build_parser().parse_args(argv)
    if args.command == "status":
        return _status(args, environ)
    if args.command == "snapshot":
        return _snapshot(args, environ)
    if args.command == "selftest":
        return _selftest(environ)
    return _report(args, environ)


if __name__ == "__main__":
    sys.exit(main())
