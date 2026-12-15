#!/usr/bin/env python3
"""Runs a command either with no controlling terminal or inside a pty that answers the y/N prompt.

usage: leakcheck_pty.py notty -- CMD...
       leakcheck_pty.py pty ANSWER -- CMD...
       leakcheck_pty.py ptyahead ANSWER -- CMD...   (types "y" before the command starts, then answers the prompt)
       leakcheck_pty.py ptysilent -- CMD...         (never answers)
Prints the combined output, exits with the command's status (124 on timeout).
"""
import fcntl
import os
import select
import signal
import subprocess
import sys
import termios
import time

DEADLINE = 90


def run_notty(cmd):
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=DEADLINE)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        out, _ = proc.communicate()
        sys.stdout.write(out.decode("utf-8", "replace") + "\nTIMEOUT\n")
        return 124
    sys.stdout.write(out.decode("utf-8", "replace"))
    return proc.returncode


def run_pty(answer, cmd, typeahead=False):
    master, slave = os.openpty()
    pid = os.fork()
    if pid == 0:
        os.setsid()
        fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
        for fd in (0, 1, 2):
            os.dup2(slave, fd)
        os.close(master)
        if slave > 2:
            os.close(slave)
        os.execvp(cmd[0], cmd)
    os.close(slave)
    if typeahead:
        os.write(master, b"y\n")
    buf = b""
    answered = False
    end = time.monotonic() + DEADLINE
    while time.monotonic() < end:
        ready, _, _ = select.select([master], [], [], 1.0)
        if not ready:
            continue
        try:
            chunk = os.read(master, 4096)
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
        if answer is not None and not answered and b"[y/N]" in buf:
            answered = True
            os.write(master, answer.encode() + b"\n")
    else:
        os.killpg(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        sys.stdout.write(buf.decode("utf-8", "replace") + "\nTIMEOUT\n")
        return 124
    _, status = os.waitpid(pid, 0)
    sys.stdout.write(buf.decode("utf-8", "replace"))
    return os.waitstatus_to_exitcode(status)


def main(argv):
    if len(argv) >= 3 and argv[1] == "notty" and argv[2] == "--":
        return run_notty(argv[3:])
    if len(argv) >= 5 and argv[1] in ("pty", "ptyahead") and argv[3] == "--":
        return run_pty(argv[2], argv[4:], argv[1] == "ptyahead")
    if len(argv) >= 4 and argv[1] == "ptysilent" and argv[2] == "--":
        return run_pty(None, argv[3:])
    sys.stderr.write(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
