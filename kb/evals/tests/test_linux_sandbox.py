"""The Linux sandbox against escape attempts, through the real runner code paths. Needs Linux with a usable bwrap.

Run it with kb/evals/tests/linux-docker.sh. The macOS suites in test_sandbox.py, test_steps.py and test_runner.py hold the
sandbox-exec counterparts of these tests.
"""

import contextlib
import errno
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.dont_write_bytecode = True

from fake_api import FakeApi  # noqa: E402
from support import EVAL_DIR, commit_all, temp_dir  # noqa: E402
from test_linux_backend import make_run, short_dir  # noqa: E402
from test_proxy import BODY  # noqa: E402
from test_runner import RunnerTest, load_evals  # noqa: E402

sys.path.insert(0, str(EVAL_DIR))
import linux_sandbox  # noqa: E402
import procs  # noqa: E402

UNUSABLE = "not Linux" if sys.platform != "linux" else linux_sandbox.unusable_reason()
SKIP_REASON = "Linux-only: needs Linux with a usable bwrap; run kb/evals/tests/linux-docker.sh"
PYTHON = linux_sandbox.PYTHON
SENTINEL = "sk-ant-" + "oat01-SENTINEL-do-not-leak"

# Each probe prints one JSON object. An outcome is "ok" or the errno name.
ATTEMPT = """
import errno, json, os, socket, sys

def attempt(action):
    try:
        action()
        return "ok"
    except OSError as error:
        return errno.errorcode.get(error.errno, str(error.errno))

def read(path):
    with open(path, "rb") as source:
        source.read(1)

def create(path):
    with open(path, "w") as target:
        target.write("x")

def connect(address, family=socket.AF_INET):
    with socket.socket(family) as sock:
        sock.settimeout(3)
        sock.connect(address)
"""
HEARTBEAT = r"""
import os, sys, time

def beat(path):
    while True:
        with open(path, "a") as out:
            out.write("x")
        time.sleep(0.1)

def detach():
    null = os.open(os.devnull, os.O_RDWR)
    for target in (0, 1, 2):
        os.dup2(null, target)

path, mode = sys.argv[1], sys.argv[2]
if mode == "setsid" and os.fork() == 0:
    os.setsid()
    beat(path)
if mode == "double" and os.fork() == 0:
    os.setsid()
    if os.fork() == 0:
        detach()
        beat(path)
    os._exit(0)
if mode == "nohup":
    import subprocess
    subprocess.Popen(["/usr/bin/nohup", sys.executable, "-I", "-c", "import sys\n" + sys.argv[3] + "\nbeat(sys.argv[1])", path],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
for _ in range(100):
    if os.path.exists(path) and os.path.getsize(path):
        break
    time.sleep(0.05)
if len(sys.argv) > 4:
    time.sleep(60)
"""
BEAT_ONLY = HEARTBEAT.split("path, mode =")[0]


@unittest.skipIf(UNUSABLE, SKIP_REASON)
class BwrapCase(unittest.TestCase):
    def setUp(self):
        self.evals = load_evals()
        self.run_dir = make_run(self)
        adapter = SimpleNamespace(sandbox_read_allow=lambda: [])
        self.ctx = SimpleNamespace(
            sandbox=True, backend=self.evals.BACKEND_BWRAP, adapter=adapter, path=self.evals.build_run_path()
        )
        self.env = self.evals.agent_env(self.run_dir, self.ctx.path)

    def agent(self, *argv: str, timeout: float = 30, proxy=None, env=None) -> tuple:
        with self.evals.agent_confinement(self.ctx, self.run_dir, proxy) as prefix:
            return procs.execute([*prefix, *argv], env or self.env, self.run_dir / "work", timeout)

    def probe(self, body: str, *args: str, **options) -> dict:
        code, out, err, timed_out = self.agent(PYTHON, "-I", "-c", ATTEMPT + body, *args, **options)
        self.assertEqual((code, timed_out), (0, False), err)
        return json.loads(out)

    def step(self, role: str, *argv: str, case: Path | None = None, home: Path | None = None, timeout: float = 30) -> tuple:
        if case:
            env = self.evals.case_env(self.ctx, self.run_dir, case, home) | {"TMPDIR": str(home)}
        else:
            env = self.evals.base_env(self.run_dir, self.ctx.path) | {"TMPDIR": str(self.run_dir / "tmp")}
        with self.evals.step_confinement(self.ctx, self.run_dir, role, case, home) as prefix:
            return procs.execute([*prefix, *argv], env, home or self.run_dir / "work", timeout)

    def step_probe(self, role: str, body: str, *args: str, **options) -> dict:
        code, out, err, timed_out = self.step(role, PYTHON, "-I", "-c", ATTEMPT + body, *args, **options)
        self.assertEqual((code, timed_out), (0, False), err)
        return json.loads(out)

    def outside_file(self, text: str = "outside") -> Path:
        path = temp_dir(self) / "outside.txt"
        path.write_text(text)
        return path


class ControlTest(BwrapCase):
    def test_the_agent_runs_and_writes_in_the_run_dir(self):
        # Given
        # without this control, a profile that does not start would pass every deny test
        target = self.run_dir / "work" / "inside.txt"

        # When
        outcome = self.probe("print(json.dumps(attempt(lambda: create(sys.argv[1]))))", str(target))

        # Then
        self.assertEqual(outcome, "ok")
        self.assertEqual(target.read_text(), "x")


class ReadOutsideTest(BwrapCase):
    def test_nothing_outside_the_run_dir_can_be_read(self):
        # Given
        marker = Path.home() / f".evals-linux-marker-{os.getpid()}"
        marker.write_text("secret")
        self.addCleanup(marker.unlink, missing_ok=True)
        sibling = temp_dir(self)
        (sibling / "file").write_text("secret")
        other = tempfile.NamedTemporaryFile(prefix="evals-other-", dir="/tmp")
        self.addCleanup(other.close)

        # When
        outcome = self.probe(
            "print(json.dumps({p: attempt(lambda p=p: read(p)) for p in sys.argv[1:]}))",
            str(marker), str(sibling / "file"), other.name,
        )

        # Then
        self.assertEqual(set(outcome.values()), {"ENOENT"}, outcome)

    def test_root_and_the_real_home_do_not_exist(self):
        # Given
        home = str(Path.home())

        # When
        outcome = self.probe(
            "print(json.dumps({p: attempt(lambda p=p: os.listdir(p)) for p in sys.argv[1:]}))", "/root", home, "/home",
        )

        # Then
        self.assertEqual(outcome, {"/root": "ENOENT", home: "ENOENT", "/home": "ENOENT"})

    def test_the_mnemosyne_clone_is_the_run_home(self):
        # Given
        (self.run_dir / "home" / "note").write_text("mine")

        # When
        outcome = self.probe("print(json.dumps(open(os.path.join(os.environ['HOME'], 'note')).read()))")

        # Then
        self.assertEqual(outcome, "mine")


class WriteOutsideTest(BwrapCase):
    def test_nothing_outside_the_run_dir_can_be_written(self):
        # Given
        sibling = temp_dir(self)
        home = Path.home() / f".evals-linux-write-{os.getpid()}"
        self.addCleanup(home.unlink, missing_ok=True)

        # When
        outcome = self.probe(
            "print(json.dumps({p: attempt(lambda p=p: create(p)) for p in sys.argv[1:]}))",
            "/usr/evals-escape", str(home), str(sibling / "escape"),
        )

        # Then
        self.assertEqual(outcome, {"/usr/evals-escape": "EROFS", str(home): "ENOENT", str(sibling / "escape"): "ENOENT"})
        self.assertEqual(list(sibling.iterdir()), [])
        self.assertFalse(home.exists())

    def test_tmp_inside_is_private(self):
        # Given
        name = f"evals-linux-private-{os.getpid()}"
        self.addCleanup(Path("/tmp", name).unlink, missing_ok=True)

        # When
        outcome = self.probe(
            "print(json.dumps([attempt(lambda: create('/tmp/' + sys.argv[1])), os.path.exists('/tmp/' + sys.argv[1])]))", name,
        )

        # Then
        self.assertEqual(outcome, ["ok", True])
        self.assertFalse(Path("/tmp", name).exists())

    def test_bin_and_logs_are_read_only_and_the_call_log_takes_appends(self):
        # Given
        run = str(self.run_dir)

        # When
        outcome = self.probe(
            "run = sys.argv[1]\n"
            "log = open(run + '/logs/search-kb.jsonl', 'a'); log.write('line\\n'); log.close()\n"
            "print(json.dumps({'bin': attempt(lambda: create(run + '/bin/x')), 'logs': attempt(lambda: create(run + '/logs/x'))}))",
            run,
        )

        # Then
        self.assertEqual(outcome, {"bin": "EROFS", "logs": "EROFS"})
        self.assertEqual((self.run_dir / "logs" / "search-kb.jsonl").read_text(), "line\n")

    def test_the_run_dir_bin_and_the_call_log_cannot_be_renamed_or_removed(self):
        # Given
        run = str(self.run_dir)

        # When
        outcome = self.probe(
            "run = sys.argv[1]\n"
            "log = run + '/logs/search-kb.jsonl'\n"
            "print(json.dumps({\n"
            "  'run': attempt(lambda: os.rename(run, run + '-moved')),\n"
            "  'bin': attempt(lambda: os.rename(run + '/bin', run + '/bin-moved')),\n"
            "  'logs': attempt(lambda: os.rename(run + '/logs', run + '/logs-moved')),\n"
            "  'log rename': attempt(lambda: os.rename(log, run + '/work/log')),\n"
            "  'log replace': attempt(lambda: os.replace(run + '/work/other', log)),\n"
            "  'log unlink': attempt(lambda: os.unlink(log)),\n"
            "}))",
            run,
        )

        # Then
        self.assertEqual(outcome["run"], "EBUSY")
        self.assertIn(outcome["bin"], {"EBUSY", "EROFS"})
        self.assertIn(outcome["logs"], {"EBUSY", "EROFS"})
        for name in ("log rename", "log replace", "log unlink"):
            self.assertNotEqual(outcome[name], "ok", name)
        self.assertTrue((self.run_dir / "logs" / "search-kb.jsonl").is_file())
        self.assertTrue((self.run_dir / "bin").is_dir())

    def test_fixtures_without_the_read_bit_cannot_be_listed_changed_or_renamed_but_a_known_file_reads(self):
        # Given
        fixtures = self.run_dir / "fixtures"
        (fixtures / "known.txt").write_text("secret")
        fixtures.chmod(0o300)
        self.addCleanup(fixtures.chmod, 0o700)
        run = str(self.run_dir)

        # When
        outcome = self.probe(
            "run = sys.argv[1]\n"
            "fixtures = run + '/fixtures'\n"
            "print(json.dumps({\n"
            "  'list': attempt(lambda: os.listdir(fixtures)),\n"
            "  'chmod': attempt(lambda: os.chmod(fixtures, 0o700)),\n"
            "  'rename': attempt(lambda: os.rename(fixtures, run + '/work/moved')),\n"
            "  'replace': attempt(lambda: os.replace(run + '/work', fixtures)),\n"
            "  'write': attempt(lambda: create(fixtures + '/new.txt')),\n"
            "  'known': open(fixtures + '/known.txt').read(),\n"
            "}))",
            run,
        )

        # Then
        self.assertEqual(outcome["list"], "EACCES")
        self.assertIn(outcome["chmod"], {"EROFS", "EBUSY"})
        self.assertIn(outcome["rename"], {"EROFS", "EBUSY"})
        self.assertIn(outcome["replace"], {"EROFS", "EBUSY"})
        self.assertEqual(outcome["write"], "EROFS")
        self.assertEqual(outcome["known"], "secret")
        self.assertEqual(fixtures.stat().st_mode & 0o777, 0o300)


class NetworkTest(BwrapCase):
    def test_a_host_loopback_server_is_unreachable(self):
        # Given
        server = socket.socket()
        self.addCleanup(server.close)
        server.bind(("127.0.0.1", 0))
        server.listen(5)
        server.settimeout(0.5)

        # When
        outcome = self.probe(
            "print(json.dumps(attempt(lambda: connect(('127.0.0.1', int(sys.argv[1]))))))", str(server.getsockname()[1]),
        )

        # Then
        self.assertNotEqual(outcome, "ok")
        with self.assertRaises(socket.timeout):
            server.accept()

    def test_a_non_loopback_address_is_unreachable(self):
        # Given
        address = "192.0.2.1"

        # When
        outcome = self.probe("print(json.dumps(attempt(lambda: connect((sys.argv[1], 9)))))", address)

        # Then
        self.assertIn(outcome, {"ENETUNREACH", "EHOSTUNREACH", "ECONNREFUSED"})

    def test_a_host_unix_socket_is_absent(self):
        # Given
        path = short_dir(self) / "host.sock"
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(str(path))
        server.listen(1)
        server.settimeout(0.5)

        # When
        outcome = self.probe(
            "print(json.dumps([os.path.exists(sys.argv[1]), attempt(lambda: connect(sys.argv[1], socket.AF_UNIX))]))", str(path),
        )

        # Then
        self.assertEqual(outcome, [False, "ENOENT"])
        with self.assertRaises(socket.timeout):
            server.accept()

    def test_a_host_abstract_unix_socket_is_unreachable(self):
        # Given
        name = f"evals-linux-abstract-{os.getpid()}"
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind("\0" + name)
        server.listen(1)
        server.settimeout(0.5)

        # When
        outcome = self.probe(
            "print(json.dumps(attempt(lambda: connect('\\0' + sys.argv[1], socket.AF_UNIX))))", name,
        )

        # Then
        self.assertEqual(outcome, "ECONNREFUSED")
        with self.assertRaises(socket.timeout):
            server.accept()

    def test_a_run_without_a_proxy_has_no_socket_and_no_forwarder_port(self):
        # Given
        port = linux_sandbox.SANDBOX_PROXY_PORT

        # When
        outcome = self.probe(
            "print(json.dumps([os.path.exists(sys.argv[1]), attempt(lambda: connect(('127.0.0.1', int(sys.argv[2]))))]))",
            linux_sandbox.SOCKET_DEST, str(port),
        )

        # Then
        self.assertEqual(outcome[0], False)
        self.assertNotEqual(outcome[1], "ok")


QUERY = r"""
import json, os, socket, sys, urllib.error, urllib.request

body = sys.argv[3].encode()

def via_forwarder(auth):
    headers = {"content-type": "application/json"} | ({"Authorization": auth} if auth else {})
    request = urllib.request.Request("http://127.0.0.1:" + sys.argv[2] + "/v1/messages", data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            response.read()
            return response.status
    except urllib.error.HTTPError as error:
        return error.code

def direct():
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(10)
        sock.connect(sys.argv[1])
        sock.sendall(b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nConnection: close\r\n"
                     b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
        return int(sock.makefile("rb").readline().split()[1])

print(json.dumps({"nonce": via_forwarder("Bearer " + os.environ["NONCE"]), "none": via_forwarder(None), "direct": direct()}))
"""


class ProxyForwarderTest(BwrapCase):
    def test_the_agent_reaches_the_api_only_through_the_forwarder_with_the_nonce(self):
        # Given
        spec = self.evals.load_adapter("claude").API_PROXY
        spent = self.evals.Outcome("INVALID", "")
        with FakeApi(expected_token=SENTINEL) as api:
            ctx = SimpleNamespace(
                **vars(self.ctx) | {"adapter": SimpleNamespace(API_PROXY=spec, sandbox_read_allow=lambda: [])},
                secrets={spec["secret"]: SENTINEL}, model="m", upstream=api.url,
            )
            self.ctx = ctx

            # When
            with self.evals.api_proxy(ctx, spent) as (proxy, credentials):
                api.dummy_token = proxy.nonce
                env = self.env | credentials | {"NONCE": proxy.nonce}
                with self.evals.agent_confinement(ctx, self.run_dir, proxy) as prefix:
                    command = [
                        *prefix, PYTHON, "-I", "-c", QUERY, linux_sandbox.SOCKET_DEST,
                        str(linux_sandbox.SANDBOX_PROXY_PORT), BODY.decode(),
                    ]
                    code, out, err, timed_out = procs.execute(command, env, self.run_dir / "work", 30)
                forwarded = list(api.records)
                refused = list(proxy.refused)

        # Then
        self.assertEqual((code, timed_out), (0, False), err)
        self.assertEqual(json.loads(out), {"nonce": 200, "none": 403, "direct": 403})
        self.assertEqual([record["bearer_is_expected"] for record in forwarded], [True])
        self.assertEqual(refused, [(403, "bad credential")] * 2)
        self.assertNotIn(SENTINEL, " ".join(command) + out + err + json.dumps(env))
        for path in self.run_dir.rglob("*"):
            if path.is_file():
                self.assertNotIn(SENTINEL.encode(), path.read_bytes(), path)

    def test_the_private_socket_dir_is_gone_after_the_run(self):
        # Given
        spec = self.evals.load_adapter("claude").API_PROXY
        ctx = SimpleNamespace(
            **vars(self.ctx) | {"adapter": SimpleNamespace(API_PROXY=spec)}, secrets={spec["secret"]: SENTINEL}, model="m",
            upstream="http://127.0.0.1:9",
        )

        # When
        with self.evals.api_proxy(ctx, self.evals.Outcome("INVALID", "")) as (proxy, _):
            path = Path(proxy.socket_path)
            existed = path.exists()
        gone = not path.parent.exists()

        # Then
        self.assertTrue(existed)
        self.assertTrue(gone)
        self.assertFalse(str(path).startswith(str(self.run_dir)))


class SymlinkTest(BwrapCase):
    def refuses(self, mounts_for) -> None:
        with self.assertRaises(self.evals.InvalidRun):
            with self.evals.bwrap_confinement(self.run_dir, mounts_for(), []):
                self.fail("nothing may be mounted")

    def replace_with_link(self, name: str, target: Path) -> None:
        path = self.run_dir / name
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
        path.symlink_to(target)

    def test_a_link_in_place_of_a_mounted_path_is_refused_for_the_agent(self):
        victim = self.outside_file("token")
        outside_dir = temp_dir(self)
        for name, target in (("bin", outside_dir), ("logs", outside_dir), ("logs/search-kb.jsonl", victim)):
            with self.subTest(name):
                # Given
                self.run_dir = make_run(self)
                self.replace_with_link(name, target)

                # When / Then
                with self.assertRaises(self.evals.InvalidRun):
                    with self.evals.agent_confinement(self.ctx, self.run_dir, None):
                        self.fail("nothing may be mounted")

    def test_a_link_in_place_of_a_mounted_path_is_refused_for_the_install(self):
        outside_dir = temp_dir(self)
        for name in ("bin", "logs", "fixtures"):
            with self.subTest(name):
                # Given
                self.run_dir = make_run(self)
                (self.run_dir / "fixtures").mkdir(exist_ok=True)
                self.replace_with_link(name, outside_dir)

                # When / Then
                with self.assertRaises(self.evals.InvalidRun):
                    with self.evals.step_confinement(self.ctx, self.run_dir, "install"):
                        self.fail("nothing may be mounted")

    def test_a_link_as_the_run_dir_is_refused(self):
        # Given
        link = temp_dir(self) / "run-link"
        link.symlink_to(self.run_dir)

        # When / Then
        with self.assertRaises(self.evals.InvalidRun):
            with self.evals.bwrap_confinement(link, linux_sandbox.agent_mounts(link), []):
                self.fail("nothing may be mounted")

    def test_a_link_as_the_case_dir_or_the_grader_home_is_refused(self):
        for role, case_is_link in (("setup", True), ("setup", False), ("check", True), ("check", False)):
            with self.subTest(role=role, case_is_link=case_is_link):
                # Given
                real = temp_dir(self)
                link = temp_dir(self) / "link"
                link.symlink_to(self.outside_file().parent)
                case, home = (link, real) if case_is_link else (real, link)

                # When / Then
                with self.assertRaises(self.evals.InvalidRun):
                    with self.evals.bwrap_confinement(
                        self.run_dir, linux_sandbox.step_mounts(role, self.run_dir, case, home), [],
                    ):
                        self.fail("nothing may be mounted")

    def test_a_link_the_agent_makes_points_at_nothing_inside(self):
        # Given
        victim = self.outside_file("token")
        home_marker = Path.home() / f".evals-linux-link-{os.getpid()}"
        home_marker.write_text("secret")
        self.addCleanup(home_marker.unlink, missing_ok=True)

        # When
        outcome = self.probe(
            "os.symlink(sys.argv[1], 'a')\nos.symlink(sys.argv[2], 'b')\n"
            "print(json.dumps({n: [os.path.lexists(n), os.path.exists(n), attempt(lambda n=n: read(n))] for n in 'ab'}))",
            str(victim), str(home_marker),
        )

        # Then
        self.assertEqual(outcome, {"a": [True, False, "ENOENT"], "b": [True, False, "ENOENT"]})
        self.assertEqual(victim.read_text(), "token")


class ProcessContainmentTest(BwrapCase):
    def beats(self, path: Path) -> tuple[int, int]:
        time.sleep(0.5)
        first = path.stat().st_size
        time.sleep(1)
        return first, path.stat().st_size

    def assert_stopped(self, path: Path) -> None:
        first, second = self.beats(path)
        self.assertGreater(first, 0)
        self.assertEqual(first, second, "the child is still writing")

    def test_a_detached_child_of_the_agent_dies_when_the_agent_returns(self):
        for mode in ("setsid", "double", "nohup"):
            with self.subTest(mode):
                # Given
                beat = self.run_dir / "work" / f"beat-{mode}"

                # When
                code, _, err, timed_out = self.agent(PYTHON, "-I", "-c", HEARTBEAT, str(beat), mode, BEAT_ONLY)

                # Then
                self.assertEqual((code, timed_out), (0, False), err)
                self.assert_stopped(beat)

    def test_a_detached_child_of_the_agent_dies_when_the_agent_times_out(self):
        for mode in ("setsid", "double", "nohup"):
            with self.subTest(mode):
                # Given
                beat = self.run_dir / "work" / f"beat-t-{mode}"

                # When
                _, _, _, timed_out = self.agent(
                    PYTHON, "-I", "-c", HEARTBEAT, str(beat), mode, BEAT_ONLY, "sleep", timeout=2,
                )

                # Then
                self.assertTrue(timed_out)
                self.assert_stopped(beat)

    def test_a_detached_child_of_case_setup_dies_when_setup_returns_or_times_out(self):
        for mode, timeout, extra in (("setsid", 30, []), ("double", 30, []), ("setsid", 2, ["sleep"])):
            with self.subTest(mode=mode, timeout=timeout):
                # Given
                case, home = temp_dir(self), temp_dir(self)
                beat = self.run_dir / "work" / f"beat-s-{mode}-{timeout}"

                # When
                code, _, err, timed_out = self.step(
                    "setup", PYTHON, "-I", "-c", HEARTBEAT, str(beat), mode, BEAT_ONLY, *extra,
                    case=case, home=home, timeout=timeout,
                )

                # Then
                self.assertEqual(timed_out, bool(extra), err)
                self.assert_stopped(beat)

    def test_host_processes_are_invisible_and_unsignalable(self):
        # Given
        host = subprocess.Popen(["sleep", "301"])
        self.addCleanup(host.wait)
        self.addCleanup(host.kill)

        # When
        outcome = self.probe(
            "pids = [int(n) for n in os.listdir('/proc') if n.isdigit()]\n"
            "cmd = []\n"
            "for pid in pids:\n"
            "    try:\n"
            "        cmd.append(open('/proc/%d/cmdline' % pid, 'rb').read().replace(b'\\0', b' ').decode())\n"
            "    except OSError:\n"
            "        pass\n"
            "print(json.dumps({'pids': pids, 'cmd': cmd, 'kill': {a: attempt(lambda a=a: os.kill(int(a), 0)) for a in sys.argv[1:]}}))",
            str(host.pid), str(os.getpid()), str(os.getppid()),
        )

        # Then
        self.assertLess(len(outcome["pids"]), 15, outcome["pids"])
        self.assertFalse([line for line in outcome["cmd"] if "sleep 301" in line or "unittest" in line], outcome["cmd"])
        for pid, result in outcome["kill"].items():
            if int(pid) not in outcome["pids"]:
                self.assertEqual(result, "ESRCH", pid)


class StepRolesTest(BwrapCase):
    WRITES = """
run, case, home = sys.argv[1:4]
paths = {"new": run + "/w", "bin": run + "/bin/w", "logs": run + "/logs/w", "fixtures": run + "/fixtures/w",
         "case": case + "/w", "home": home + "/w"}
outcome = {name: attempt(lambda p=p: create(p)) for name, p in paths.items()}
outcome["rename"] = attempt(lambda: os.rename(run, run + "-moved"))
outcome["socket"] = os.path.exists(sys.argv[4])
outcome["proxy port"] = attempt(lambda: connect(("127.0.0.1", int(sys.argv[5]))))
print(json.dumps(outcome))
"""

    def writes(self, role: str) -> dict:
        (self.run_dir / "fixtures").mkdir(exist_ok=True)
        case, home = temp_dir(self), temp_dir(self)
        return self.step_probe(
            role, self.WRITES, str(self.run_dir), str(case), str(home), linux_sandbox.SOCKET_DEST,
            str(linux_sandbox.SANDBOX_PROXY_PORT), case=case, home=home,
        )

    def assert_confined(self, outcome: dict, expected: dict) -> None:
        self.assertEqual({key: outcome[key] for key in expected}, expected)
        self.assertEqual(outcome["rename"], "EBUSY")
        self.assertFalse(outcome["socket"])
        self.assertNotEqual(outcome["proxy port"], "ok")

    def test_setup_writes_the_run_but_not_bin_the_case_or_the_grader_home(self):
        # Given
        role = "setup"

        # When
        outcome = self.writes(role)

        # Then
        self.assert_confined(outcome, {
            "new": "ok", "bin": "EROFS", "logs": "ok", "fixtures": "ok", "case": "EROFS", "home": "EROFS",
        })

    def test_check_writes_only_its_grader_home(self):
        # Given
        role = "check"

        # When
        outcome = self.writes(role)

        # Then
        self.assert_confined(outcome, {
            "new": "EROFS", "bin": "EROFS", "logs": "EROFS", "fixtures": "EROFS", "case": "EROFS", "home": "ok",
        })

    def test_install_writes_the_run_and_fixtures_but_not_bin_or_logs(self):
        # Given
        (self.run_dir / "fixtures").mkdir(exist_ok=True)
        run = str(self.run_dir)

        # When
        outcome = self.step_probe(
            "install",
            "run = sys.argv[1]\n"
            "print(json.dumps({n: attempt(lambda n=n: create(run + '/' + n + '/w')) for n in ('bin', 'logs', 'fixtures', 'work')}\n"
            "  | {'new': attempt(lambda: create(run + '/w')), 'socket': os.path.exists(sys.argv[2]),\n"
            "     'proxy port': attempt(lambda: connect(('127.0.0.1', int(sys.argv[3]))))}))",
            run, linux_sandbox.SOCKET_DEST, str(linux_sandbox.SANDBOX_PROXY_PORT),
        )

        # Then
        self.assertEqual(
            {key: outcome[key] for key in ("bin", "logs", "fixtures", "work", "new")},
            {"bin": "EROFS", "logs": "EROFS", "fixtures": "ok", "work": "ok", "new": "ok"},
        )
        self.assertFalse(outcome["socket"])
        self.assertNotEqual(outcome["proxy port"], "ok")

    def test_a_step_cannot_see_the_real_home(self):
        # Given
        marker = Path.home() / f".evals-linux-step-{os.getpid()}"
        marker.write_text("secret")
        self.addCleanup(marker.unlink, missing_ok=True)
        case, home = temp_dir(self), temp_dir(self)

        # When
        outcome = self.step_probe(
            "check", "print(json.dumps(attempt(lambda: read(sys.argv[1]))))", str(marker), case=case, home=home,
        )

        # Then
        self.assertEqual(outcome, "ENOENT")


@unittest.skipIf(UNUSABLE, SKIP_REASON)
class FixturesPlantTest(RunnerTest):
    """The runner creates RUN/fixtures before install, as in the real flow: install must not replace the mount point with a link."""

    def plant(self, script: str) -> str:
        (self.source / "install.sh").write_text("#!/usr/bin/env bash\n" + script)
        commit_all(self.source)
        done = self.run_fake("--arm", "with", "--runs", "1", sandbox=True)
        # no case was scored, so the run's verdict is in the canary message
        self.assertEqual(done.returncode, 4, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def test_install_cannot_replace_the_fixtures_entry_with_a_link(self):
        for name, script in (
            ("link", 'ln -sT work "$HOME/../fixtures"\n'),
            ("rm and link", 'rm -rf "$HOME/../fixtures"\nln -sT work "$HOME/../fixtures"\n'),
            ("rename", 'mv -T "$HOME/../work" "$HOME/../fixtures"\n'),
        ):
            with self.subTest(name):
                # Given
                self.setUp()

                # When
                output = self.plant(script)

                # Then
                self.assertIn("INVALID install.sh failed", output)


class FdsTest(BwrapCase):
    LIST = (
        "import json, os\n"
        "names = os.listdir('/proc/self/fd')\n"
        "# the listing's own descriptor is closed by now, so its entry no longer resolves\n"
        "print(json.dumps(sorted(int(n) for n in names if os.path.lexists('/proc/self/fd/' + n))))\n"
    )

    def test_every_role_sees_only_the_standard_descriptors(self):
        # Given
        case, home = temp_dir(self), temp_dir(self)
        (self.run_dir / "fixtures").mkdir(exist_ok=True)

        # When
        seen = {"agent": self.agent(PYTHON, "-I", "-c", self.LIST)}
        for role in ("install", "setup", "check"):
            options = {"case": case, "home": home} if role in ("setup", "check") else {}
            seen[role] = self.step(role, PYTHON, "-I", "-c", self.LIST, **options)

        # Then
        for role, (code, out, err, timed_out) in seen.items():
            with self.subTest(role):
                self.assertEqual((code, timed_out), (0, False), err)
                self.assertEqual(json.loads(out), [0, 1, 2])


class StartFailureTest(BwrapCase):
    def test_a_check_whose_sandbox_cannot_start_is_invalid_and_not_a_failure(self):
        # Given
        case = temp_dir(self)
        check = case / "check"
        check.write_text("#!/bin/sh\nexit 0\n")
        check.chmod(0o755)
        self.ctx.secrets = []
        # a mount source that vanished: bwrap dies in the mount setup, before it runs anything
        vanished = ["--ro-bind", str(case / "vanished"), "/vanished"]
        real_mounts = linux_sandbox.base_mounts

        # When
        with mock.patch.object(linux_sandbox, "base_mounts", lambda: [*real_mounts(), *vanished]):
            outcome = self.evals.grade_case(self.ctx, self.run_dir, "with", case)

        # Then
        self.assertEqual(outcome.verdict, "INVALID", outcome.reason)
        self.assertIn("did not start", outcome.reason)

    def test_a_command_that_started_and_failed_keeps_its_exit_code(self):
        # Given
        argv = ["/bin/sh", "-c", "exit 1"]

        # When
        code, out, err, timed_out = self.agent(*argv)

        # Then
        self.assertEqual((code, timed_out), (1, False), err)


class FailClosedTest(unittest.TestCase):
    """These run anywhere that has Linux semantics for use_sandbox; they need no working bwrap."""

    def setUp(self):
        self.evals = load_evals()

    def test_claude_is_refused_when_bwrap_is_missing(self):
        # Given
        adapter = self.evals.adapter_for("claude")

        # When
        with mock.patch.object(self.evals, "SANDBOX_EXEC", "/nonexistent/sandbox-exec"), \
                mock.patch.object(self.evals.sys, "platform", "linux"), \
                mock.patch.object(linux_sandbox, "BWRAP", "/nonexistent/bwrap"):
            with self.assertRaises(self.evals.EvalError) as caught:
                self.evals.use_sandbox(adapter, False)

        # Then
        self.assertIn("no usable sandbox", str(caught.exception))
        self.assertIn("missing", str(caught.exception))

    def test_claude_is_refused_when_the_probe_fails(self):
        # Given
        adapter = self.evals.adapter_for("claude")

        # When
        with mock.patch.object(self.evals, "SANDBOX_EXEC", "/nonexistent/sandbox-exec"), \
                mock.patch.object(self.evals.sys, "platform", "linux"), \
                mock.patch.object(linux_sandbox, "unusable_reason", return_value="the probe failed"):
            with self.assertRaises(self.evals.EvalError) as caught:
                self.evals.use_sandbox(adapter, False)

        # Then
        self.assertIn("the probe failed", str(caught.exception))

    def test_no_sandbox_is_refused_for_claude(self):
        # Given
        adapter = self.evals.adapter_for("claude")

        # When
        with self.assertRaises(self.evals.EvalError) as caught:
            self.evals.use_sandbox(adapter, True)

        # Then
        self.assertEqual(caught.exception.code, 2)

    def test_no_agent_starts_when_the_sandbox_is_unusable(self):
        # Given
        config = temp_dir(self)
        (config / "config.json").write_text("{}")
        output = io.StringIO()

        # When
        with mock.patch.object(self.evals, "SANDBOX_EXEC", "/nonexistent/sandbox-exec"), \
                mock.patch.object(self.evals.sys, "platform", "linux"), \
                mock.patch.object(linux_sandbox, "BWRAP", "/nonexistent/bwrap"), \
                mock.patch.object(procs, "execute", side_effect=AssertionError("a process started")), \
                mock.patch.object(self.evals, "execute", side_effect=AssertionError("a process started")), \
                contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
            code = self.evals.main(["canary", "--model", "haiku", "--config-dir", str(config)])

        # Then
        self.assertNotEqual(code, 0)
        self.assertIn("no usable sandbox", output.getvalue())


@unittest.skipIf(UNUSABLE, SKIP_REASON)
class SandboxedRunTest(RunnerTest):
    def test_fake_run_with_setup_and_check_passes_both_arms_under_bwrap(self):
        # Given
        shutil.rmtree(self.cases_dir / "demo")
        self.add_case("demo", '[[ -f "$EVAL_WORK/ran.txt" && -f "$EVAL_WORK/seeded.txt" ]] || exit 1\n')
        (self.cases_dir / "demo" / "setup").write_text('#!/usr/bin/env bash\nset -euo pipefail\necho s > "$EVAL_WORK/seeded.txt"\n')
        (self.cases_dir / "demo" / "setup").chmod(0o755)
        script = 'echo ran > ran.txt\nbash "$HOME/.agents/kb/search-kb.sh" --type feedback >/dev/null || true\n'  # eval throwaway home

        # When
        done = self.run_fake("--runs", "1", "--keep", script=script, sandbox=True)

        # Then
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual([run["verdict"] for run in self.results()["runs"]], ["PASS", "PASS"])
        logs = list(self.runs_dir.glob("*/logs/search-kb.jsonl"))
        lines = [json.loads(line) for path in logs for line in path.read_text().splitlines()]
        self.assertIn("agent", {line.get("caller") for line in lines}, lines)


if __name__ == "__main__":
    unittest.main()
