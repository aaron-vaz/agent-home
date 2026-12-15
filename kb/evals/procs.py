"""Runs a command in its own process group, and kills the whole group when the command ends."""

from __future__ import annotations

import contextlib
import contextvars
import os
import re
import signal
import subprocess
import time
from pathlib import Path

DRAIN_TIMEOUT_S = 5
EXIT_POLL_S = 0.2

# What the commands started inside a "confined" block need: descriptors for bind mounts, and the environment
# moved into the argv. It is set by the backend that built the prefix; the adapters keep calling run() as before.
_confinement: contextvars.ContextVar = contextvars.ContextVar("confinement", default=None)


@contextlib.contextmanager
def confined(confinement):
    """confinement.apply(command, env) -> (command, env, fds to pass), for commands that carry its prefix."""
    token = _confinement.set(confinement)
    try:
        yield
    finally:
        _confinement.reset(token)


# bwrap reports its child before it sets the mounts up in it, so a failed mount setup still has a record: only its
# own die() message, which starts a line, tells it apart from the command's exit 1
DIED = re.compile(r"^bwrap: ", re.MULTILINE)


class NotStarted(RuntimeError):
    """The confined command never ran: the sandbox could not be set up, which is not a result of the command."""


def started(read_end: int) -> bool:
    """Whether bwrap reported a child. Read after the process exits and never blocks, even if something holds the pipe."""
    try:
        os.set_blocking(read_end, False)
        data = os.read(read_end, 65536)
    except OSError:
        return False
    return b'"child-pid"' in data


def kill_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def drain(process: subprocess.Popen) -> tuple[bytes, bytes]:
    try:
        return process.communicate(timeout=DRAIN_TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        # a child in its own session still holds the pipes: keep what arrived and stop reading
        process.stdout.close()
        process.stderr.close()
        process.wait()
        return error.stdout or b"", error.stderr or b""


def close_all(*descriptors: int | None) -> None:
    for descriptor in descriptors:
        if descriptor is not None:
            os.close(descriptor)


def execute(command: list[str], env: dict[str, str], cwd: Path, timeout: float) -> tuple[int, str, str, bool]:
    confinement = _confinement.get()
    pass_fds: tuple[int, ...] = ()
    read_end = write_end = None
    if getattr(confinement, "reports_start", False):
        read_end, write_end = os.pipe()
    try:
        if confinement:
            command, env, pass_fds = confinement.apply(command, env, status_fd=write_end) if write_end is not None \
                else confinement.apply(command, env)
        process = subprocess.Popen(
            command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, start_new_session=True, pass_fds=pass_fds,
        )
    except BaseException:
        close_all(read_end, write_end)
        raise
    # a command that carries no prefix got no flag: it has no record to wait for
    expects_record = write_end is not None and "--json-status-fd" in command
    close_all(write_end)
    if not expects_record:
        close_all(read_end)
        read_end = None
    deadline = time.monotonic() + timeout
    timed_out = False
    try:
        while True:
            try:
                out, err = process.communicate(timeout=max(0, min(EXIT_POLL_S, deadline - time.monotonic())))
                break
            except subprocess.TimeoutExpired:
                exited = process.poll() is not None
                if not exited and time.monotonic() < deadline:
                    continue
                # the exit code of an exited command counts, even if something it started still holds the pipes
                timed_out = not exited
                kill_group(process)
                out, err = drain(process)
                break
    finally:
        # Kills this process group only. A child that starts its own session can outlive it
        # (and the tripwire snapshot); its writes stay sandboxed.
        kill_group(process)
        reported = read_end is None or started(read_end)
        close_all(read_end)
    if expects_record and not timed_out:
        text = err.decode(errors="replace")
        if not reported or (process.returncode == 1 and DIED.search(text)):
            raise NotStarted(f"the sandbox did not start (exit {process.returncode}): {text.strip()[-500:]}")
    return process.returncode, out.decode(errors="replace"), err.decode(errors="replace"), timed_out


def run(command: list[str], env: dict[str, str], cwd: Path, timeout: float) -> subprocess.CompletedProcess:
    """Like subprocess.run with captured output, but no child in the group survives the call."""
    code, out, err, timed_out = execute(command, env, cwd, timeout)
    if timed_out:
        raise subprocess.TimeoutExpired(command, timeout)
    return subprocess.CompletedProcess(command, code, out, err)
