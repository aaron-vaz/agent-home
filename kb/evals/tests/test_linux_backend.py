"""The Linux backend: the bwrap argv, the descriptors, the backend choice and the forwarder. Offline, runs on macOS too."""

import contextlib
import io
import os
import shutil
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.dont_write_bytecode = True

from support import EVAL_DIR, temp_dir  # noqa: E402
from test_runner import load_evals  # noqa: E402

sys.path.insert(0, str(EVAL_DIR))
import linux_sandbox  # noqa: E402
import procs  # noqa: E402

REAL_OPEN = linux_sandbox.open_nofollow


def short_dir(test) -> Path:
    # a unix socket path must fit in 104 bytes
    path = Path(os.path.realpath(tempfile.mkdtemp(prefix="evals-lb-", dir="/tmp")))
    test.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


def make_run(test) -> Path:
    run = temp_dir(test)
    for name in ("bin", "logs", "work", "home", "tmp", "fixtures"):
        (run / name).mkdir()
    (run / "logs" / "search-kb.jsonl").write_text("")
    return run


def option_values(args: list[str], option: str) -> list[list[str]]:
    return [args[index + 1 : index + 3] for index, value in enumerate(args) if value == option]


def fake_socket_open(path, kind):
    # macOS cannot open a socket file; Linux opens it with O_PATH
    if kind == "socket":
        return os.open(os.devnull, os.O_RDONLY)
    return REAL_OPEN(path, kind)


class FixturesGuardTest(unittest.TestCase):
    def setUp(self):
        self.evals = load_evals()
        self.run_dir = make_run(self)
        self.bwrap = SimpleNamespace(sandbox=True, backend=self.evals.BACKEND_BWRAP)

    def test_a_real_directory_passes(self):
        # Given
        (self.run_dir / "fixtures").mkdir(exist_ok=True)

        # When / Then
        self.evals.require_fixtures_dir(self.bwrap, self.run_dir, "install")

    def test_a_missing_entry_a_link_and_a_file_are_invalid(self):
        for name, plant in (
            ("missing", lambda path: None),
            ("link", lambda path: path.symlink_to("work")),
            ("file", lambda path: path.write_text("x")),
        ):
            with self.subTest(name):
                # Given
                run = make_run(self)
                (run / "fixtures").rmdir()
                plant(run / "fixtures")

                # When / Then
                with self.assertRaises(self.evals.InvalidRun):
                    self.evals.require_fixtures_dir(self.bwrap, run, "install")

    def test_sandbox_exec_and_unsandboxed_runs_are_not_checked(self):
        # Given
        contexts = [
            SimpleNamespace(sandbox=True, backend=self.evals.BACKEND_SANDBOX_EXEC),
            SimpleNamespace(sandbox=False, backend=self.evals.BACKEND_BWRAP),
        ]

        # When / Then
        for ctx in contexts:
            self.evals.require_fixtures_dir(ctx, self.run_dir, "install")


class ArgvTest(unittest.TestCase):
    def setUp(self):
        self.run_dir = make_run(self)

    def build(self, mounts, **options):
        with contextlib.ExitStack() as stack:
            confinement = stack.enter_context(linux_sandbox.confine(mounts, self.run_dir, [], **options))
            return confinement.prefix, confinement.fds

    def test_every_confined_command_gets_the_namespace_and_environment_flags(self):
        # Given
        mounts = linux_sandbox.agent_mounts(self.run_dir)

        # When
        prefix, _ = self.build(mounts)

        # Then
        self.assertEqual(prefix[0], "/usr/bin/bwrap")
        for flag in ("--unshare-all", "--disable-userns", "--die-with-parent", "--new-session", "--clearenv"):
            self.assertIn(flag, prefix)
        self.assertEqual(option_values(prefix, "--cap-drop"), [["ALL", "--clearenv"]])
        self.assertEqual(option_values(prefix, "--proc"), [["/proc", "--tmpfs"]])
        self.assertEqual(option_values(prefix, "--tmpfs")[0][0], "/tmp")
        self.assertEqual(prefix[-1], "--")

    def test_nothing_of_the_real_home_is_bound(self):
        # Given
        mounts = linux_sandbox.agent_mounts(self.run_dir)

        # When
        prefix, _ = self.build(mounts)

        # Then
        home = str(Path.home())
        self.assertFalse([arg for arg in prefix if arg == home or arg.startswith(home + "/")], prefix)
        self.assertNotIn("/home", prefix)
        self.assertNotIn("/root", prefix)

    def test_the_agent_layout_mirrors_the_macos_profile(self):
        # Given
        run = str(self.run_dir)

        # When
        prefix, fds = self.build(linux_sandbox.agent_mounts(self.run_dir))

        # Then
        rw = [dest for _, dest in option_values(prefix, "--bind-fd")]
        ro = [dest for _, dest in option_values(prefix, "--ro-bind-fd")]
        self.assertEqual(rw, [run, f"{run}/logs/search-kb.jsonl"])
        self.assertEqual(ro, [f"{run}/bin", f"{run}/logs", f"{run}/fixtures"])
        self.assertEqual(sorted(int(fd) for fd, _ in option_values(prefix, "--bind-fd") + option_values(prefix, "--ro-bind-fd")), sorted(fds))
        self.assertTrue(prefix.index(run) < prefix.index(f"{run}/bin") < prefix.index(f"{run}/logs/search-kb.jsonl"))

    def test_the_agent_gets_fixtures_read_only_after_the_run_bind_and_requires_it(self):
        # Given
        run = str(self.run_dir)
        fixtures = [mount for mount in linux_sandbox.agent_mounts(self.run_dir) if mount.path == self.run_dir / "fixtures"]

        # When
        prefix, _ = self.build(linux_sandbox.agent_mounts(self.run_dir))

        # Then
        self.assertEqual([(mount.writable, mount.optional) for mount in fixtures], [(False, False)])
        self.assertIn(f"{run}/fixtures", [dest for _, dest in option_values(prefix, "--ro-bind-fd")])
        self.assertTrue(prefix.index(run) < prefix.index(f"{run}/fixtures"))
        (self.run_dir / "fixtures").rmdir()
        with self.assertRaises(linux_sandbox.UnsafeMount):
            self.build(linux_sandbox.agent_mounts(self.run_dir))

    def test_the_run_dir_is_never_bound_by_path(self):
        # Given
        run = str(self.run_dir)

        # When
        prefix, _ = self.build(linux_sandbox.agent_mounts(self.run_dir))

        # Then
        for option in ("--bind", "--ro-bind"):
            self.assertFalse([pair for pair in option_values(prefix, option) if pair[0].startswith(run)])

    def test_the_agent_without_a_proxy_has_no_socket_and_no_forwarder(self):
        # Given
        mounts = linux_sandbox.agent_mounts(self.run_dir)

        # When
        prefix, _ = self.build(mounts)

        # Then
        self.assertNotIn(linux_sandbox.SOCKET_DEST, prefix)
        self.assertNotIn(linux_sandbox.FORWARDER, prefix)
        self.assertNotIn("/usr/bin/python3", prefix)

    def test_the_proxy_socket_alone_is_bound_and_the_forwarder_is_the_entry_command(self):
        # Given
        private = short_dir(self)
        (private / "api.sock").touch()
        socket_mount = linux_sandbox.Mount(private / "api.sock", True, "socket")

        # When
        with mock.patch.object(linux_sandbox, "open_nofollow", fake_socket_open):
            prefix, _ = self.build(linux_sandbox.agent_mounts(self.run_dir), socket=socket_mount, port=18080)

        # Then
        dests = [dest for _, dest in option_values(prefix, "--bind-fd")]
        self.assertIn(linux_sandbox.SOCKET_DEST, dests)
        self.assertNotIn(str(private), " ".join(prefix))
        end = prefix.index("--", prefix.index(linux_sandbox.SOCKET_DEST))
        self.assertEqual(
            prefix[end + 1 :],
            ["/usr/bin/python3", "-I", "-c", linux_sandbox.FORWARDER, linux_sandbox.SOCKET_DEST, "18080", "--"],
        )

    def test_install_writes_the_run_but_not_bin_logs_or_the_fixtures_entry(self):
        # Given
        (self.run_dir / "fixtures").mkdir(exist_ok=True)
        run = str(self.run_dir)

        # When
        prefix, _ = self.build(linux_sandbox.step_mounts("install", self.run_dir, None, None))

        # Then
        rw = [dest for _, dest in option_values(prefix, "--bind-fd")]
        ro = [dest for _, dest in option_values(prefix, "--ro-bind-fd")]
        self.assertEqual(rw, [run, f"{run}/fixtures"])
        self.assertEqual(ro, [f"{run}/bin", f"{run}/logs"])
        self.assertNotIn(linux_sandbox.SOCKET_DEST, prefix)
        self.assertNotIn(linux_sandbox.FORWARDER, prefix)

    def test_the_install_mounts_include_fixtures_as_required(self):
        # Given
        mounts = linux_sandbox.step_mounts("install", self.run_dir, None, None)

        # When
        fixtures = [mount for mount in mounts if mount.path == self.run_dir / "fixtures"]

        # Then
        self.assertEqual([(mount.writable, mount.optional) for mount in fixtures], [(True, False)])
        (self.run_dir / "fixtures").rmdir()
        with self.assertRaises(linux_sandbox.UnsafeMount):
            self.build(mounts)

    def test_setup_has_a_read_only_case_dir_and_grader_home(self):
        # Given
        case, home = temp_dir(self), temp_dir(self)

        # When
        prefix, _ = self.build(linux_sandbox.step_mounts("setup", self.run_dir, case, home))

        # Then
        rw = [dest for _, dest in option_values(prefix, "--bind-fd")]
        ro = [dest for _, dest in option_values(prefix, "--ro-bind-fd")]
        self.assertEqual(rw, [str(self.run_dir)])
        self.assertEqual(ro, [f"{self.run_dir}/bin", str(case), str(home)])
        self.assertNotIn(linux_sandbox.SOCKET_DEST, prefix)

    def test_check_reads_the_run_and_writes_only_its_grader_home(self):
        # Given
        case, home = temp_dir(self), temp_dir(self)

        # When
        prefix, _ = self.build(linux_sandbox.step_mounts("check", self.run_dir, case, home))

        # Then
        rw = [dest for _, dest in option_values(prefix, "--bind-fd")]
        ro = [dest for _, dest in option_values(prefix, "--ro-bind-fd")]
        self.assertEqual(rw, [str(home)])
        self.assertEqual(ro, [str(self.run_dir), str(case)])

    def test_a_relative_path_is_refused(self):
        # Given
        mounts = [linux_sandbox.Mount(Path("relative/dir"), True)]

        # When / Then
        with self.assertRaises(linux_sandbox.UnsafeMount):
            self.build(mounts)

    def test_a_newline_in_a_path_is_refused(self):
        # Given
        odd = self.run_dir / "a\nb"
        odd.mkdir()

        # When / Then
        with self.assertRaises(linux_sandbox.UnsafeMount):
            self.build([linux_sandbox.Mount(odd, False)])

    def test_no_descriptor_is_left_open_after_a_refusal(self):
        # Given
        before = set(os.listdir("/dev/fd"))
        mounts = [linux_sandbox.Mount(self.run_dir, True), linux_sandbox.Mount(Path("relative"), True)]

        # When
        with self.assertRaises(linux_sandbox.UnsafeMount):
            self.build(mounts)

        # Then
        self.assertEqual(set(os.listdir("/dev/fd")) - before, set())


class OpenTest(unittest.TestCase):
    def setUp(self):
        self.run_dir = make_run(self)

    def test_a_link_where_a_directory_is_expected_is_refused(self):
        # Given
        victim = temp_dir(self)
        (self.run_dir / "bin").rmdir()
        os.symlink(victim, self.run_dir / "bin")

        # When / Then
        with self.assertRaises(linux_sandbox.UnsafeMount):
            linux_sandbox.open_nofollow(self.run_dir / "bin", "dir")

    def test_a_link_in_a_parent_component_is_refused(self):
        # Given
        victim = temp_dir(self)
        (victim / "logs").mkdir()
        shutil.rmtree(self.run_dir / "work")
        os.symlink(victim, self.run_dir / "work")

        # When / Then
        with self.assertRaises(linux_sandbox.UnsafeMount):
            linux_sandbox.open_nofollow(self.run_dir / "work" / "logs", "dir")

    def test_a_link_where_a_file_is_expected_is_refused(self):
        # Given
        victim = self.run_dir / "victim"
        victim.write_text("data")
        log = self.run_dir / "logs" / "search-kb.jsonl"
        log.unlink()
        os.symlink(victim, log)

        # When / Then
        with self.assertRaises(linux_sandbox.UnsafeMount):
            linux_sandbox.open_nofollow(log, "file")

    def test_a_hard_linked_file_is_refused(self):
        # Given
        log = self.run_dir / "logs" / "search-kb.jsonl"
        os.link(log, self.run_dir / "other")

        # When / Then
        with self.assertRaises(linux_sandbox.UnsafeMount):
            linux_sandbox.open_nofollow(log, "file")

    def test_a_file_where_a_directory_is_expected_is_refused(self):
        # Given
        (self.run_dir / "fixtures").rmdir()
        (self.run_dir / "fixtures").write_text("x")

        # When / Then
        with self.assertRaises(linux_sandbox.UnsafeMount):
            linux_sandbox.open_nofollow(self.run_dir / "fixtures", "dir")

    def test_the_descriptor_names_the_directory_that_was_checked(self):
        # Given
        before = os.stat(self.run_dir / "bin")

        # When
        descriptor = linux_sandbox.open_nofollow(self.run_dir / "bin", "dir")
        self.addCleanup(os.close, descriptor)

        # Then
        info = os.fstat(descriptor)
        self.assertEqual((info.st_dev, info.st_ino), (before.st_dev, before.st_ino))

    def test_an_absent_optional_mount_is_skipped_and_a_required_one_is_an_error(self):
        # Given
        (self.run_dir / "fixtures").rmdir()
        optional = [linux_sandbox.Mount(self.run_dir / "fixtures", True, optional=True)]
        required = [linux_sandbox.Mount(self.run_dir / "fixtures", True)]

        # When
        with linux_sandbox.confine(optional, self.run_dir, []) as confinement:
            skipped = confinement.fds

        # Then
        self.assertEqual(skipped, ())
        with self.assertRaises(linux_sandbox.UnsafeMount):
            with linux_sandbox.confine(required, self.run_dir, []):
                pass

    def test_an_invalid_run_comes_out_of_the_runner_layer(self):
        # Given
        evals = load_evals()
        context = SimpleNamespace(
            sandbox=True, backend="bwrap", path="/usr/bin:/bin", adapter=SimpleNamespace(sandbox_read_allow=lambda: []),
        )
        os.rmdir(self.run_dir / "bin")
        os.symlink(temp_dir(self), self.run_dir / "bin")

        # When / Then
        with self.assertRaises(evals.InvalidRun):
            with evals.agent_confinement(context, self.run_dir, None):
                pass


class ApplyTest(unittest.TestCase):
    def setUp(self):
        self.run_dir = make_run(self)

    def test_the_environment_goes_into_the_argv_and_not_into_popen(self):
        # Given
        with linux_sandbox.confine([linux_sandbox.Mount(self.run_dir, True)], self.run_dir, []) as confinement:
            command = [*confinement.prefix, "bash", "-c", "true"]

            # When
            wrapped, env, fds = confinement.apply(command, {"PATH": "/usr/bin", "NOTE": "a b\nc"})

        # Then
        self.assertEqual(env, {})
        self.assertEqual(fds, confinement.fds)
        at = wrapped.index("--clearenv") + 1
        self.assertEqual(wrapped[at : at + 6], ["--setenv", "PATH", "/usr/bin", "--setenv", "NOTE", "a b\nc"])
        self.assertEqual(wrapped[-3:], ["bash", "-c", "true"])

    def test_a_command_without_the_prefix_is_left_alone(self):
        # Given
        with linux_sandbox.confine([linux_sandbox.Mount(self.run_dir, True)], self.run_dir, []) as confinement:
            # When
            wrapped, env, fds = confinement.apply(["echo", "x"], {"A": "b"})

        # Then
        self.assertEqual((wrapped, env, fds), (["echo", "x"], {"A": "b"}, ()))

    def test_a_bad_variable_name_is_refused(self):
        # Given
        with linux_sandbox.confine([linux_sandbox.Mount(self.run_dir, True)], self.run_dir, []) as confinement:
            command = [*confinement.prefix, "true"]

            # When / Then
            with self.assertRaises(linux_sandbox.UnsafeMount):
                confinement.apply(command, {"A=B": "c"})

    def test_procs_passes_the_descriptors_and_the_rewritten_command_to_popen(self):
        # Given
        descriptor = os.open(os.devnull, os.O_RDONLY)
        self.addCleanup(os.close, descriptor)
        code = "import os, sys; os.fstat(int(sys.argv[1])); print(os.environ.get('LEAK', 'clean'))"

        class Stub:
            def apply(self, command, env):
                return [sys.executable, "-I", "-c", code, str(descriptor)], {}, (descriptor,)

        # When
        with procs.confined(Stub()):
            done = procs.run(["ignored"], {"LEAK": "secret"}, self.run_dir, 30)

        # Then
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "clean"), done.stderr)

    def test_procs_outside_the_block_does_not_rewrite(self):
        # Given
        command = [sys.executable, "-c", "print('plain')"]

        # When
        done = procs.run(command, dict(os.environ), self.run_dir, 30)

        # Then
        self.assertEqual(done.stdout.strip(), "plain")


class StartFailureTest(unittest.TestCase):
    def setUp(self):
        self.evals = load_evals()
        self.run_dir = make_run(self)
        self.case_dir = temp_dir(self)
        script = self.case_dir / "check"
        script.write_text("#!/bin/sh\nexit 0\n")
        script.chmod(0o755)

    def grade_with(self, body: str) -> object:
        stub = temp_dir(self) / "bwrap"
        stub.write_text(body)
        stub.chmod(0o755)
        ctx = SimpleNamespace(
            sandbox=True, backend="bwrap", path="/usr/bin:/bin", adapter=self.evals.adapter_for("fake"), secrets=[],
        )
        with mock.patch.object(linux_sandbox, "BWRAP", str(stub)):
            return self.evals.grade_case(ctx, self.run_dir, "with", self.case_dir)

    def test_a_check_whose_sandbox_cannot_start_is_invalid_and_not_a_failure(self):
        # Given
        body = "#!/bin/sh\necho 'bwrap: Can not make mount' >&2\nexit 1\n"

        # When
        outcome = self.grade_with(body)

        # Then
        self.assertEqual(outcome.verdict, "INVALID")

    def test_a_check_whose_mount_setup_died_after_the_child_record_is_invalid(self):
        # Given
        body = "#!/bin/sh\nwhile [ \"$1\" != --json-status-fd ]; do shift; done\n" \
            "echo '{\"child-pid\": 1}' >&$2\necho \"bwrap: Can't find source path /x\" >&2\nexit 1\n"

        # When
        outcome = self.grade_with(body)

        # Then
        self.assertEqual(outcome.verdict, "INVALID")
        self.assertIn("did not start", outcome.reason)

    def test_a_check_that_ran_and_exited_1_still_fails(self):
        # Given
        body = "#!/bin/sh\nwhile [ \"$1\" != --json-status-fd ]; do shift; done\n" \
            "echo '{\"child-pid\": 1}' >&$2\nexit 1\n"

        # When
        outcome = self.grade_with(body)

        # Then
        self.assertEqual(outcome.verdict, "FAIL")


class SelectionTest(unittest.TestCase):
    def setUp(self):
        self.evals = load_evals()
        self.tmp = temp_dir(self)
        self.claude = self.evals.adapter_for("claude")
        self.fake = self.evals.adapter_for("fake")
        for patcher in (
            mock.patch.object(self.evals, "SANDBOX_EXEC", str(self.tmp / "no-sandbox-exec")),
            mock.patch("sys.platform", "linux"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def bwrap(self, body: str | None, mode: int = 0o755):
        path = self.tmp / "bwrap"
        if body is not None:
            path.write_text("#!/bin/sh\n" + body)
            path.chmod(mode)
        patcher = mock.patch.object(linux_sandbox, "BWRAP", str(path))
        patcher.start()
        self.addCleanup(patcher.stop)

    def refusal(self, adapter) -> str:
        with self.assertRaises(self.evals.EvalError) as raised:
            self.evals.use_sandbox(adapter, False)
        return str(raised.exception)

    def test_a_usable_bwrap_is_the_backend(self):
        # Given
        self.bwrap("exit 0\n")

        # When
        backend = self.evals.use_sandbox(self.claude, False)

        # Then
        self.assertEqual(backend, "bwrap")

    def test_the_probe_runs_the_namespace_flags_and_true(self):
        # Given
        log = self.tmp / "argv"
        self.bwrap(f'printf "%s\\n" "$@" > {log}\n')

        # When
        self.evals.use_sandbox(self.claude, False)

        # Then
        argv = log.read_text().split("\n")
        for flag in ("--unshare-all", "--disable-userns", "--die-with-parent", "--new-session", "--cap-drop"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[-2:], ["/usr/bin/true", ""])

    def test_a_missing_bwrap_refuses_claude(self):
        # Given
        self.bwrap(None)

        # When
        message = self.refusal(self.claude)

        # Then
        self.assertIn("missing", message)

    def test_a_setuid_bwrap_refuses_claude(self):
        # Given
        self.bwrap("exit 0\n", 0o4755)

        # When
        message = self.refusal(self.claude)

        # Then
        self.assertIn("setuid", message)

    def test_a_failed_probe_refuses_claude_with_bwrap_s_message(self):
        # Given
        self.bwrap("echo 'bwrap: No permissions to create new namespace' >&2\nexit 1\n")

        # When
        message = self.refusal(self.claude)

        # Then
        self.assertIn("No permissions to create new namespace", message)
        self.assertIn("user namespaces", message)

    def test_the_fake_harness_falls_back_to_running_unsandboxed(self):
        # Given
        self.bwrap(None)

        # When
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            backend = self.evals.use_sandbox(self.fake, False)

        # Then
        self.assertEqual(backend, "")
        self.assertIn("warning: no usable sandbox", stderr.getvalue())
        self.assertIn("running unsandboxed", stderr.getvalue())

    def test_no_sandbox_is_still_refused_for_claude(self):
        # Given
        self.bwrap("exit 0\n")

        # When / Then
        with self.assertRaises(self.evals.EvalError) as raised:
            self.evals.use_sandbox(self.claude, True)
        self.assertEqual(raised.exception.code, 2)

    def test_no_sandbox_is_allowed_for_the_fake_harness(self):
        # Given
        self.bwrap("exit 0\n")

        # When
        backend = self.evals.use_sandbox(self.fake, True)

        # Then
        self.assertEqual(backend, "")


class RunnerLayerTest(unittest.TestCase):
    def setUp(self):
        self.evals = load_evals()
        self.run_dir = make_run(self)
        self.ctx = SimpleNamespace(
            sandbox=True, backend="bwrap", path="/usr/bin:/bin", adapter=self.evals.adapter_for("fake"),
        )

    def test_a_step_gets_the_prefix_and_procs_wraps_commands_that_carry_it(self):
        # Given
        script = "import os, sys; print(os.environ.get('MARK', 'none'))"
        (self.run_dir / "fixtures").mkdir(exist_ok=True)

        # When
        with self.evals.step_confinement(self.ctx, self.run_dir, "install") as prefix:
            command = [*prefix, sys.executable, "-c", script]
            wrapped, env, fds = procs._confinement.get().apply(command, {"MARK": "1"})

        # Then
        self.assertEqual(prefix[0], "/usr/bin/bwrap")
        self.assertEqual(env, {})
        self.assertTrue(fds)
        self.assertIn("MARK", wrapped)
        self.assertIsNone(procs._confinement.get())

    def test_a_case_dir_with_a_newline_makes_the_run_invalid(self):
        # Given
        case = self.run_dir / "work" / "case\nname"
        case.mkdir()

        # When / Then
        with self.assertRaises(self.evals.InvalidRun):
            with self.evals.step_confinement(self.ctx, self.run_dir, "setup", case, temp_dir(self)):
                pass

    def test_the_sandbox_exec_prefix_path_is_not_taken_on_bwrap(self):
        # Given
        context = SimpleNamespace(sandbox=True, backend="bwrap", path="/usr/bin:/bin")

        # When / Then
        with self.assertRaises(RuntimeError):
            self.evals.step_prefix(context, self.run_dir, "install")

    def test_the_agent_without_a_proxy_has_no_forwarder(self):
        # Given
        self.ctx.adapter = SimpleNamespace(sandbox_read_allow=lambda: [])

        # When
        with self.evals.agent_confinement(self.ctx, self.run_dir, None) as prefix:
            pass

        # Then
        self.assertNotIn(linux_sandbox.FORWARDER, prefix)
        self.assertNotIn(linux_sandbox.SOCKET_DEST, prefix)

    def test_adapter_paths_outside_usr_are_bound_at_their_own_path_and_links_stay_links(self):
        # Given
        tools = temp_dir(self)
        version = tools / "share" / "claude" / "versions" / "1"
        version.parent.mkdir(parents=True)
        version.write_text("binary")
        (tools / "bin").mkdir()
        link = tools / "bin" / "claude"
        os.symlink("../share/claude/versions/1", link)
        self.ctx.adapter = SimpleNamespace(sandbox_read_allow=lambda: [version.parent, link])

        # When
        with self.evals.agent_confinement(self.ctx, self.run_dir, None) as prefix:
            pass

        # Then
        self.assertIn([str(version.parent), str(version.parent)], option_values(prefix, "--ro-bind"))
        self.assertIn(["../share/claude/versions/1", str(link)], option_values(prefix, "--symlink"))
        self.assertNotIn(str(tools), prefix)
        self.assertNotIn(str(Path.home()), prefix)

    def test_the_proxy_listens_on_a_private_socket_outside_the_run_dir(self):
        # Given
        seen = {}

        class StubProxy:
            refused = []
            nonce = "n"
            url = "http://127.0.0.1:1"
            port = 1

            def __init__(self, token, **options):
                seen.update(options)

            def start(self):
                return self

            def close(self):
                seen["closed"] = True

        self.ctx.adapter = SimpleNamespace(
            API_PROXY={"upstream": "https://example.invalid", "secret": "T", "token_env": "T", "url_env": "U"},
        )
        self.ctx.secrets, self.ctx.model, self.ctx.upstream = {"T": "tok"}, "m", None

        # When
        with mock.patch.object(self.evals, "Proxy", StubProxy):
            with self.evals.api_proxy(self.ctx, SimpleNamespace()):
                private = Path(seen["unix_path"]).parent

                # Then
                self.assertEqual(seen["advertise_port"], linux_sandbox.SANDBOX_PROXY_PORT)
                self.assertFalse(private.is_relative_to(self.run_dir))
                self.assertEqual(stat.S_IMODE(private.stat().st_mode), 0o700)
        self.assertFalse(private.exists())
        self.assertTrue(seen["closed"])

    def test_the_mktemp_shim_is_left_out_on_linux_but_bin_exists(self):
        # Given
        run = temp_dir(self)

        # When
        self.evals.install_mktemp_shim(run, shim=False)

        # Then
        self.assertEqual(os.listdir(run / "bin"), [])


class ForwarderTest(unittest.TestCase):
    """The in-sandbox entry command, run on the host: it needs no bwrap."""

    def setUp(self):
        self.dir = short_dir(self)
        self.path = str(self.dir / "api.sock")

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.rfile.readline()
                self.wfile.write(b"relayed\n")

        self.server = socketserver.ThreadingUnixStreamServer(self.path, Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]

    def forward(self, agent_code: str) -> subprocess.CompletedProcess:
        command = [sys.executable, "-I", "-c", linux_sandbox.FORWARDER, self.path, str(self.port), "--",
                   sys.executable, "-c", agent_code]
        return subprocess.run(command, capture_output=True, text=True, timeout=60)

    def test_the_agent_reaches_the_socket_through_the_loopback_port_and_its_exit_code_is_kept(self):
        # Given
        agent = (
            "import socket, sys; s = socket.create_connection(('127.0.0.1', %d)); s.sendall(b'hi\\n');"
            "print(s.makefile().readline().strip()); sys.exit(7)" % self.port
        )

        # When
        done = self.forward(agent)

        # Then
        self.assertEqual((done.returncode, done.stdout.strip()), (7, "relayed"), done.stderr)

    def test_a_signal_death_of_the_agent_is_128_plus_the_signal(self):
        # Given
        agent = "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"

        # When
        done = self.forward(agent)

        # Then
        self.assertEqual(done.returncode, 128 + 15, done.stderr)

    def test_the_port_is_listening_before_the_agent_starts(self):
        # Given
        agent = "import socket, sys; socket.create_connection(('127.0.0.1', %d), timeout=5).close()" % self.port

        # When
        done = self.forward(agent)

        # Then
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_an_agent_that_cannot_start_exits_127(self):
        # Given
        command = [sys.executable, "-I", "-c", linux_sandbox.FORWARDER, self.path, str(self.port), "--", "/nonexistent/agent"]

        # When
        done = subprocess.run(command, capture_output=True, text=True, timeout=60)

        # Then
        self.assertEqual(done.returncode, 127)
        self.assertIn("cannot start", done.stderr)


if __name__ == "__main__":
    unittest.main()
