"""Linux backend of the eval runner: every confined command runs under bubblewrap.

The same zero-trust rules as the macOS profiles: no network, nothing of the real home, writes only where the
role allows. Every bind source under the run dir is opened without following links and handed to bwrap as a
descriptor, because bwrap itself follows a link in a source path as the runner's user.
"""

from __future__ import annotations

import contextlib
import errno
import os
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

BWRAP = "/usr/bin/bwrap"
PYTHON = "/usr/bin/python3"
PROBE_TIMEOUT_S = 30
SOCKET_DEST = "/run/agent-evals/api.sock"
# the port the agent's base URL names inside the sandbox; the forwarder listens on it
SANDBOX_PROXY_PORT = 18080

# --clearenv stays last: the runner's own variables go right after it, as --setenv
BASE_FLAGS = (
    "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent", "--new-session", "--cap-drop", "ALL", "--clearenv",
)
# a link on the host (merged /usr) is a link inside, otherwise the directory is bound
SYSTEM_LINKS = ("/bin", "/sbin", "/lib", "/lib64")
ETC_FILES = (
    "passwd", "group", "nsswitch.conf", "ld.so.cache", "ld.so.conf", "ld.so.conf.d", "localtime", "ssl",
    "ca-certificates", "alternatives",
)
# an O_PATH descriptor names the inode without opening it; the fallback only serves the offline tests on macOS
O_PATH = getattr(os, "O_PATH", os.O_RDONLY)

# Runs inside the sandbox as the entry command: python3 -I -c FORWARDER SOCKET PORT -- AGENT ARGV...
# It listens on 127.0.0.1:PORT first, then starts the agent, and relays each connection to the one bound socket.
FORWARDER = r"""
import os, socket, sys, threading

path, port, argv = sys.argv[1], int(sys.argv[2]), sys.argv[4:]
listener = socket.socket()
listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
listener.bind(("127.0.0.1", port))
listener.listen(64)

child = os.fork()
if child == 0:
    listener.close()
    try:
        os.execvp(argv[0], argv)
    except OSError as error:
        print(f"cannot start {argv[0]}: {error}", file=sys.stderr)
        os._exit(127)

def pump(source, sink):
    try:
        while data := source.recv(65536):
            sink.sendall(data)
    except OSError:
        pass
    try:
        sink.shutdown(socket.SHUT_WR)
    except OSError:
        pass

def relay(client):
    upstream = socket.socket(socket.AF_UNIX)
    try:
        upstream.connect(path)
        back = threading.Thread(target=pump, args=(upstream, client))
        back.start()
        pump(client, upstream)
        back.join()
    except OSError:
        pass
    finally:
        client.close()
        upstream.close()

def serve():
    while True:
        try:
            client, _ = listener.accept()
        except OSError:
            return
        threading.Thread(target=relay, args=(client,), daemon=True).start()

threading.Thread(target=serve, daemon=True).start()
status = os.waitpid(child, 0)[1]
code = os.waitstatus_to_exitcode(status)
os._exit(code if code >= 0 else 128 - code)
"""


class UnsafeMount(ValueError):
    """A path that must not be handed to bwrap: the run is invalid."""


@dataclass(frozen=True)
class Mount:
    path: Path
    writable: bool
    kind: str = "dir"  # dir, file or socket
    optional: bool = False


@dataclass(frozen=True)
class Confinement:
    prefix: list[str]
    fds: tuple[int, ...]
    env_at: int
    # procs reads a start record from bwrap on a pipe of its own for each command
    reports_start = True

    def apply(
        self, command: list[str], env: dict[str, str], status_fd: int | None = None,
    ) -> tuple[list[str], dict[str, str], tuple[int, ...]]:
        """(command, environment for Popen, descriptors to pass): the variables go into the argv, not the environment.

        bwrap writes a JSON line with its child-pid to status_fd once the sandbox is up, and nothing if it dies first.
        """
        if list(command[: len(self.prefix)]) != self.prefix:
            return command, env, ()
        setenv = []
        for name, value in env.items():
            if not name or "=" in name or "\0" in name or "\0" in value:
                raise UnsafeMount(f"cannot pass the variable {name!r} into the sandbox")
            setenv += ["--setenv", name, value]
        fds = self.fds
        if status_fd is not None:
            setenv += ["--json-status-fd", str(status_fd)]
            fds = (*fds, status_fd)
        return [*command[: self.env_at], *setenv, *command[self.env_at :]], {}, fds


def safe(path: Path | str) -> str:
    text = str(path)
    if not os.path.isabs(text):
        raise UnsafeMount(f"not an absolute path: {text!r}")
    if "\0" in text or "\n" in text:
        raise UnsafeMount(f"a NUL or newline in the path: {text!r}")
    return text


def unusable_reason() -> str | None:
    """Why bwrap cannot confine here, or None. It runs the exact namespace set that every command will use."""
    try:
        info = os.stat(BWRAP)
    except FileNotFoundError:
        return f"{BWRAP} is missing (install bubblewrap)"
    if info.st_mode & stat.S_ISUID:
        return f"{BWRAP} is setuid: refusing it, use user namespaces with an unprivileged bwrap"
    command = [BWRAP, *BASE_FLAGS, *base_mounts(), "--", "/usr/bin/true"]
    try:
        done = subprocess.run(
            command, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
            timeout=PROBE_TIMEOUT_S, env={},
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"the bwrap probe could not run: {error}"
    if done.returncode != 0:
        return (f"the bwrap probe failed (exit {done.returncode}): {done.stderr.strip()} "
                "(are user namespaces disabled or restricted, for example by AppArmor?)")
    return None


def base_mounts() -> list[str]:
    args = ["--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--ro-bind", "/usr", "/usr"]
    for name in SYSTEM_LINKS:
        if os.path.islink(name):
            args += ["--symlink", os.readlink(name), name]
        elif os.path.exists(name):
            args += ["--ro-bind", name, name]
    for name in ETC_FILES:
        path = f"/etc/{name}"
        if os.path.lexists(path):
            args += ["--ro-bind", path, path]
    return args


def tool_mounts(paths: list[Path], run: Path) -> list[str]:
    """Read-only binds for tools and libraries outside /usr: at their own path, never a parent such as ~/.local."""
    args = []
    for path in dict.fromkeys(paths):
        text = safe(path)
        # the host's /usr is bound whole, links in it included
        if path.is_relative_to("/usr") or path.is_relative_to(run):
            continue
        if path.is_symlink():
            args += ["--symlink", os.readlink(path), text]
        elif path.exists():
            args += ["--ro-bind", text, text]
    return args


def open_nofollow(path: Path | str, kind: str) -> int:
    """A descriptor of the path, opened from / one component at a time, none of them a link."""
    text = safe(path)
    parts = Path(text).parts[1:]
    if not parts:
        raise UnsafeMount("the root cannot be a mount source")
    current = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for index, part in enumerate(parts):
            last = index == len(parts) - 1
            flags = O_PATH | os.O_NOFOLLOW | (os.O_DIRECTORY if kind == "dir" or not last else 0)
            try:
                below = os.open(part, flags, dir_fd=current)
            except OSError as error:
                if error.errno not in (errno.ELOOP, errno.ENOTDIR):
                    raise
                where = "/" + "/".join(parts[: index + 1])
                raise UnsafeMount(f"refusing {where}: a link or not a directory") from error
            os.close(current)
            current = below
        info = os.fstat(current)
        wanted = {"dir": stat.S_ISDIR, "file": stat.S_ISREG, "socket": stat.S_ISSOCK}[kind]
        if not wanted(info.st_mode):
            raise UnsafeMount(f"refusing {text}: expected a {kind}")
        # another name of the same file can be anywhere
        if kind == "file" and info.st_nlink > 1:
            raise UnsafeMount(f"refusing {text}: a hard link")
        return current
    except BaseException:
        os.close(current)
        raise


@contextlib.contextmanager
def confine(mounts: list[Mount], run: Path, tools: list[Path], socket: Mount | None = None, port: int | None = None):
    """Yields a Confinement whose prefix runs a command under bwrap. The descriptors close when the block ends."""
    fds: list[int] = []
    try:
        args = [BWRAP, *BASE_FLAGS]
        env_at = len(args)
        args += [*base_mounts(), *tool_mounts(tools, run)]
        for mount in mounts:
            try:
                descriptor = open_nofollow(mount.path, mount.kind)
            except FileNotFoundError as error:
                if mount.optional:
                    continue
                raise UnsafeMount(f"{mount.path} is missing") from error
            fds.append(descriptor)
            args += ["--bind-fd" if mount.writable else "--ro-bind-fd", str(descriptor), str(mount.path)]
        args.append("--")
        if socket:
            descriptor = open_nofollow(socket.path, "socket")
            fds.append(descriptor)
            args[-1:-1] = ["--bind-fd", str(descriptor), SOCKET_DEST]
            args += [PYTHON, "-I", "-c", FORWARDER, SOCKET_DEST, str(port), "--"]
        yield Confinement(args, tuple(fds), env_at)
    finally:
        for descriptor in fds:
            os.close(descriptor)


def agent_mounts(run: Path) -> list[Mount]:
    """sandbox.sb: the run is writable; bin and logs are not, and only the call log takes data.

    fixtures is read-only: the mount point cannot be chmodded, renamed or replaced, so a mode that setup removed stays removed.
    """
    return [
        Mount(run, True), Mount(run / "bin", False), Mount(run / "logs", False),
        Mount(run / "logs" / "search-kb.jsonl", True, "file"), Mount(run / "fixtures", False),
    ]


def step_mounts(role: str, run: Path, case_dir: Path | None, home: Path | None) -> list[Mount]:
    """step-<role>.sb. An absent bin stays absent, so that a script cannot plant one for the runner to trust."""
    if role == "check":
        mounts = [Mount(run, False)]
    else:
        mounts = [Mount(run, True), Mount(run / "bin", False, optional=True)]
    if role == "install":
        # a mount point cannot be replaced by a link or renamed: the runner creates fixtures before install
        mounts += [Mount(run / "logs", False, optional=True), Mount(run / "fixtures", True)]
    if case_dir:
        mounts.append(Mount(case_dir, False))
    if home:
        mounts.append(Mount(home, role == "check"))
    return mounts
