"""kb-learn schedule: install, remove and report the unattended-run job.

macOS gets a launchd agent, Linux a systemd user timer. The job only ever runs
<stable path>/kb/kb-learn run --if-due, where the stable path is the symlink ~/.config/mnemosyne/home that
install.sh keeps, so moving the clone or --adopt never needs new job files. The token file is the per-machine
switch: without it the run exits quietly. Only a file that carries our marker is overwritten or removed.
install and uninstall also unload and remove a job left under the names used before the rename, but only when it
carries the old marker.
"""
from __future__ import annotations

import os
import plistlib
import pwd
import shutil
import subprocess
import sys
import tempfile

LABEL = "dev.mnemosyne.kb-learn"
SERVICE_UNIT = "mnemosyne-kb-learn.service"
TIMER_UNIT = "mnemosyne-kb-learn.timer"
PLIST_MARKER = "<!-- managed by mnemosyne -->"
UNIT_MARKER = "# managed by mnemosyne"
LEGACY_NAME = "agent-home"  # legacy agent-home
LEGACY_LABEL = "dev.agent-home.kb-learn"  # legacy agent-home
LEGACY_SERVICE_UNIT = "agent-home-kb-learn.service"  # legacy agent-home
LEGACY_TIMER_UNIT = "agent-home-kb-learn.timer"  # legacy agent-home
LEGACY_PLIST_MARKER = "<!-- managed by agent-home -->"  # legacy agent-home
LEGACY_UNIT_MARKER = "# managed by agent-home"  # legacy agent-home
CALL_TIMEOUT = 30
READ_LIMIT = 65536
UNSAFE_UNIT_PATH_CHARS = set(' \t\r\n"\'\\%$;')
# 3600 s (run_max_minutes at its maximum, 60) + 300 s (one call in progress when the limit is reached: the limit is
# checked only before each call, review.RUNNER_TIMEOUT_SECONDS) + 300 s margin. It stays the only hang guard on Linux.
TIMEOUT_START_SECONDS = 3600 + 300 + 300


def say(text):
    print("  [ .. ] " + text)


def ok(text):
    print("  [ OK ] " + text)


def warn(text):
    sys.stderr.write("  [ WARN ] " + text + "\n")


def home():
    return os.path.expanduser("~")


def stable_root():
    return os.path.join(home(), ".config", "mnemosyne", "home")


def program():
    """The only path a job file may name: through the stable symlink, never the clone's own path."""
    return os.path.join(stable_root(), "kb", "kb-learn")


def calls_allowed():
    """Talk to launchctl or systemctl only when HOME is the account's own home, so a test or a script with a
    throwaway HOME never loads a job from it. KB_LEARN_TEST=1 lifts this for the tests, which put fakes first on PATH."""
    if os.environ.get("KB_LEARN_TEST") == "1":
        return True
    try:
        return os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir) == os.path.realpath(home())
    except (KeyError, OSError):
        return False


def say_no_calls():
    say("HOME is not this account's home: job files written, nothing loaded")


def detect():
    if shutil.which("launchctl"):
        return "launchd"
    if shutil.which("systemctl"):
        return "systemd"
    return None


def plist_path():
    return os.path.join(home(), "Library", "LaunchAgents", LABEL + ".plist")


def unit_dir():
    return os.path.join(home(), ".config", "systemd", "user")


def plist_text():
    h = home()
    data = {
        "Label": LABEL,
        "ProgramArguments": [program(), "run", "--if-due"],
        "RunAtLoad": True,
        # Hourly on the hour. A StartCalendarInterval firing missed during sleep runs once at wake (launchd.plist(5)).
        "StartCalendarInterval": {"Minute": 0},
        "ThrottleInterval": 600,
        "ProcessType": "Background",
        "LowPriorityIO": True,
        "Nice": 15,
        "WorkingDirectory": h,
        "EnvironmentVariables": {
            "PATH": ":".join([h + "/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]),
            "HOME": h,
        },
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
    }
    body = plistlib.dumps(data, fmt=plistlib.FMT_XML).decode("utf-8")
    declaration, _, rest = body.partition("\n")
    return declaration + "\n" + PLIST_MARKER + "\n" + rest


def service_text():
    return "\n".join([
        UNIT_MARKER,
        "[Unit]",
        "Description=mnemosyne kb-learn reviewer (does nothing without a token file)",
        "",
        "[Service]",
        "Type=oneshot",
        "ExecStart=%s run --if-due" % program(),
        "Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "Nice=15",
        "IOSchedulingClass=idle",
        "TimeoutStartSec=%d" % TIMEOUT_START_SECONDS,
        "NoNewPrivileges=yes",
        "",
    ])


def timer_text():
    return "\n".join([
        UNIT_MARKER,
        "[Unit]",
        "Description=mnemosyne kb-learn reviewer, hourly check",
        "",
        "[Timer]",
        "OnStartupSec=5min",
        "OnCalendar=hourly",
        "Persistent=true",
        "RandomizedDelaySec=300",
        "",
        "[Install]",
        "WantedBy=timers.target",
        "",
    ])


def plist_marked(text, marker=PLIST_MARKER):
    """The marker is the exact comment line right after the XML declaration, where plist_text writes it. A file
    that only mentions the marker elsewhere (or in another comment) is not ours."""
    lines = text.splitlines()
    return len(lines) > 1 and lines[0].startswith("<?xml") and lines[1] == marker


def unit_marked(text, marker=UNIT_MARKER):
    lines = text.splitlines()
    return bool(lines) and lines[0] == marker


def legacy_plist_marked(text):
    return plist_marked(text, LEGACY_PLIST_MARKER)


def legacy_unit_marked(text):
    return unit_marked(text, LEGACY_UNIT_MARKER)


def classify(path, is_marked):
    """(state, text): state is missing, managed (carries our marker) or foreign (anything else at that path)."""
    if not os.path.lexists(path):
        return "missing", ""
    if os.path.islink(path) or not os.path.isfile(path):
        return "foreign", ""
    try:
        with open(path, "rb") as fh:
            text = fh.read(READ_LIMIT).decode("utf-8", "replace")
    except OSError:
        return "foreign", ""
    return ("managed" if is_marked(text) else "foreign"), text


def write_file(path, text, mode):
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".mnemosyne-")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def mode_of(path):
    return os.stat(path).st_mode & 0o777


def call(argv):
    """Run one tool without a shell. (returncode, first output line); a missing tool or a timeout is 127."""
    try:
        proc = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=CALL_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        return 127, ""
    text = proc.stdout.decode("utf-8", "replace").strip()
    first = text.splitlines()[0] if text else ""
    return proc.returncode, "".join(ch for ch in first if ch.isprintable())[:200]


def show(argv):
    return " ".join(argv)


def sync_file(path, want, is_marked, mode, dry):
    """Write path when it is missing or ours and different. Returns (state, changed); state foreign means untouched."""
    state, have = classify(path, is_marked)
    if state == "foreign":
        warn("%s exists and is not managed by mnemosyne: left alone" % path)
        return state, False
    if state == "managed" and have == want:
        if not dry and mode_of(path) != mode:
            os.chmod(path, mode)
        return state, False
    if dry:
        say("would write %s (mode %o)" % (path, mode))
    else:
        write_file(path, want, mode)
        ok("wrote %s" % path)
    return state, True


# ---------------------------------------------------------------- launchd

def legacy_plist_path():
    return os.path.join(home(), "Library", "LaunchAgents", LEGACY_LABEL + ".plist")


def retire_legacy_launchd(dry):
    """Unload and remove the job under the name used before the rename, when it carries the old marker. A file with
    that name and no marker is not ours: warn and leave it."""
    path = legacy_plist_path()
    state, _ = classify(path, legacy_plist_marked)
    if state == "missing":
        return
    if state == "foreign":
        warn("%s is not managed by %s: left alone" % (path, LEGACY_NAME))
        return
    bootout = ["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), LEGACY_LABEL)]
    if dry:
        say("would run " + show(bootout))
        say("would remove %s" % path)
        return
    if calls_allowed():
        call(bootout)
    os.unlink(path)
    ok("removed the job from before the rename: %s" % path)


def launchd_install(dry):
    path = plist_path()
    if classify(path, plist_marked)[0] == "foreign":
        warn("%s exists and is not managed by mnemosyne: left alone, the job from before the rename stays" % path)
        return 0
    retire_legacy_launchd(dry)
    domain = "gui/%d" % os.getuid()
    target = domain + "/" + LABEL
    state, changed = sync_file(path, plist_text(), plist_marked, 0o644, dry)
    if state == "foreign":
        return 0
    calls = dry or calls_allowed()
    if not changed:
        if dry:
            say("%s is current; would run %s and load the job when it is not loaded" % (path, show(["launchctl", "print", target])))
            return 0
        if not calls:
            ok("%s: unchanged" % path)
            return 0
        rc, _ = call(["launchctl", "print", target])
        if rc == 0:
            ok("%s: unchanged, loaded" % path)
            return 0
    bootout = ["launchctl", "bootout", target]
    bootstrap = ["launchctl", "bootstrap", domain, path]
    if dry:
        say("would run " + show(bootout))
        say("would run " + show(bootstrap))
        return 0
    if not calls:
        say_no_calls()
        return 0
    call(bootout)
    rc, detail = call(bootstrap)
    if rc != 0:
        warn("launchctl bootstrap failed (exit %d%s): the job file is in place; run it again from a login session" % (
            rc, ": " + detail if detail else ""))
        return 2
    ok("loaded %s" % target)
    return 0


def launchd_uninstall(dry):
    path = plist_path()
    retire_legacy_launchd(dry)
    state, _ = classify(path, plist_marked)
    if state == "missing":
        say("%s: not installed" % path)
        return 0
    if state == "foreign":
        warn("%s is not managed by mnemosyne: left alone" % path)
        return 0
    bootout = ["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), LABEL)]
    if dry:
        say("would run " + show(bootout))
        say("would remove %s" % path)
        return 0
    if calls_allowed():
        call(bootout)
    os.unlink(path)
    ok("removed %s" % path)
    return 0


def launchd_status():
    path = plist_path()
    state, _ = classify(path, plist_marked)
    print("job_file: %s (%s)" % (path, {"managed": "installed", "missing": "missing", "foreign": "foreign file, not ours"}[state]))
    if os.path.lexists(legacy_plist_path()):
        print("legacy_job_file: %s (job from before the rename; schedule install removes it)" % legacy_plist_path())
    if state != "managed":
        return
    if not calls_allowed():
        print("job_loaded: unknown (HOME is not this account's home)")
        return
    rc, _ = call(["launchctl", "print", "gui/%d/%s" % (os.getuid(), LABEL)])
    print("job_loaded: " + ("yes" if rc == 0 else "unknown, launchctl not available" if rc == 127 else "no"))


# ---------------------------------------------------------------- systemd

def user_manager_reachable():
    rc, _ = call(["systemctl", "--user", "show-environment"])
    return rc == 0


def systemd_paths():
    base = unit_dir()
    return os.path.join(base, SERVICE_UNIT), os.path.join(base, TIMER_UNIT)


def legacy_systemd_paths():
    base = unit_dir()
    return os.path.join(base, LEGACY_SERVICE_UNIT), os.path.join(base, LEGACY_TIMER_UNIT)


def retire_legacy_systemd(dry, reachable):
    """Disable the timer and remove the unit files left under the names used before the rename, each only when it
    carries the old marker. A file with that name and no marker is not ours: warn and leave it."""
    service, timer = legacy_systemd_paths()
    managed = []
    for path in (timer, service):
        state, _ = classify(path, legacy_unit_marked)
        if state == "foreign":
            warn("%s is not managed by %s: left alone" % (path, LEGACY_NAME))
        elif state == "managed":
            managed.append(path)
    if not managed:
        return
    disable = ["systemctl", "--user", "disable", "--now", LEGACY_TIMER_UNIT]
    reload_cmd = ["systemctl", "--user", "daemon-reload"]
    if timer in managed and reachable:
        if dry:
            say("would run " + show(disable))
        else:
            rc, _ = call(disable)
            if rc != 0:
                warn("systemctl --user disable --now %s failed (exit %d): removing the files anyway" % (LEGACY_TIMER_UNIT, rc))
    for path in managed:
        if dry:
            say("would remove %s" % path)
        else:
            os.unlink(path)
            ok("removed the job from before the rename: %s" % path)
    if reachable:
        if dry:
            say("would run " + show(reload_cmd))
        else:
            call(reload_cmd)


def systemd_install(dry):
    service, timer = systemd_paths()
    if any(ch in UNSAFE_UNIT_PATH_CHARS for ch in program()):
        warn("the path %s holds a character a unit file cannot carry: no timer installed" % program())
        return 0
    calls = dry or calls_allowed()
    if calls and not dry and not user_manager_reachable():
        warn("no systemd user manager is reachable (systemctl --user show-environment failed): no timer installed")
        return 0
    states = [classify(service, unit_marked)[0], classify(timer, unit_marked)[0]]
    if "foreign" in states:
        for path, state in zip((service, timer), states):
            if state == "foreign":
                warn("%s exists and is not managed by mnemosyne: left alone, no timer installed" % path)
        return 0
    retire_legacy_systemd(dry, calls)
    _, service_changed = sync_file(service, service_text(), unit_marked, 0o644, dry)
    _, timer_changed = sync_file(timer, timer_text(), unit_marked, 0o644, dry)
    changed = service_changed or timer_changed
    reload_cmd = ["systemctl", "--user", "daemon-reload"]
    enable = ["systemctl", "--user", "enable", "--now", TIMER_UNIT]
    restart = ["systemctl", "--user", "restart", TIMER_UNIT]
    if dry:
        if changed:
            say("would run " + show(reload_cmd))
            say("would run " + show(enable))
            if timer_changed and states[1] == "managed":
                say("would run " + show(restart))
        else:
            say("unit files are current; would check the timer is enabled and enable it when it is not")
        return 0
    if not calls:
        if changed:
            say_no_calls()
        return 0
    if not changed:
        rc, _ = call(["systemctl", "--user", "is-enabled", TIMER_UNIT])
        if rc == 0:
            ok("%s: unchanged, enabled" % timer)
            return 0
    if changed:
        rc, _ = call(reload_cmd)
        if rc != 0:
            warn("systemctl --user daemon-reload failed (exit %d)" % rc)
            return 2
    rc, detail = call(enable)
    if rc != 0:
        warn("systemctl --user enable --now failed (exit %d%s)" % (rc, ": " + detail if detail else ""))
        return 2
    if timer_changed and states[1] == "managed":
        call(restart)
    ok("enabled %s" % TIMER_UNIT)
    return 0


def systemd_uninstall(dry):
    service, timer = systemd_paths()
    legacy_present = any(classify(path, legacy_unit_marked)[0] == "managed" for path in legacy_systemd_paths())
    found = [(path, classify(path, unit_marked)[0]) for path in (timer, service)]
    for path, state in found:
        if state == "foreign":
            warn("%s is not managed by mnemosyne: left alone" % path)
    managed = [path for path, state in found if state == "managed"]
    if not managed and not legacy_present:
        say("no mnemosyne timer files installed")
        return 0
    reachable = dry or (calls_allowed() and user_manager_reachable())
    if not reachable:
        warn("no systemd user manager is reachable: removing the files only")
    retire_legacy_systemd(dry, reachable)
    if not managed:
        return 0
    disable = ["systemctl", "--user", "disable", "--now", TIMER_UNIT]
    reload_cmd = ["systemctl", "--user", "daemon-reload"]
    if timer in managed and reachable:
        if dry:
            say("would run " + show(disable))
        else:
            rc, _ = call(disable)
            if rc != 0:
                warn("systemctl --user disable --now failed (exit %d): removing the files anyway" % rc)
    for path in managed:
        if dry:
            say("would remove %s" % path)
        else:
            os.unlink(path)
            ok("removed %s" % path)
    if reachable:
        if dry:
            say("would run " + show(reload_cmd))
        else:
            call(reload_cmd)
    return 0


def systemd_status():
    service, timer = systemd_paths()
    states = []
    for path in (service, timer):
        state, _ = classify(path, unit_marked)
        states.append(state)
        print("job_file: %s (%s)" % (path, {"managed": "installed", "missing": "missing", "foreign": "foreign file, not ours"}[state]))
    for path in legacy_systemd_paths():
        if os.path.lexists(path):
            print("legacy_job_file: %s (job from before the rename; schedule install removes it)" % path)
    if states[1] != "managed":
        return
    if not calls_allowed():
        print("job_enabled: unknown (HOME is not this account's home)")
        return
    rc, _ = call(["systemctl", "--user", "is-enabled", TIMER_UNIT])
    print("job_enabled: " + ("yes" if rc == 0 else "unknown, no systemd user manager" if rc == 127 else "no"))


# ---------------------------------------------------------------- commands

def need_stable_program(dry):
    if dry or os.path.exists(program()):
        return True
    warn("%s does not exist: run install.sh from the clone first (it links %s)" % (program(), stable_root()))
    return False


def install(dry):
    mode = detect()
    if mode is None:
        say("neither launchctl nor systemctl found: no unattended job installed")
        return 0
    if not need_stable_program(dry):
        return 2
    return launchd_install(dry) if mode == "launchd" else systemd_install(dry)


def uninstall(dry):
    mode = detect()
    if mode is None:
        say("neither launchctl nor systemctl found: nothing to remove")
        return 0
    return launchd_uninstall(dry) if mode == "launchd" else systemd_uninstall(dry)


def status(extra_lines):
    mode = detect()
    print("schedule_platform: " + {"launchd": "macos (launchd agent)", "systemd": "linux (systemd user timer)", None: "none (no launchctl or systemctl)"}[mode])
    print("stable_path: %s (%s)" % (program(), "ok" if os.path.exists(program()) else "missing: run install.sh"))
    if mode == "launchd":
        launchd_status()
    elif mode == "systemd":
        systemd_status()
    for line in extra_lines():
        print(line)
    return 0
