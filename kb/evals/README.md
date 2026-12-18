# Agent evals

Does the agent behave differently with this repo's instruction files and KB hooks? `evals.py` runs each case headless in a throwaway home and grades what the run left behind.

## What it measures

| Term | Meaning |
|------|---------|
| arm `with` | the repo unpacked as `home/.agents` of the run (the throwaway home) and installed by its root `install.sh`, as on a real machine |
| arm `without` | the same, minus `CLAUDE.md`, `persona.md`, `rules/` and `hooks/` in the agent's `~/.claude` (there is no `~/.claude/AGENTS.md`) and, in the copy at `home/.agents`, `global/AGENTS.md`, `global/persona.md`, `adapters/claude/{CLAUDE.md,rules,hooks}` and `adapters/opencode/{AGENTS.md,agents.d}`, and the `hooks`, `statusLine` and `subagentStatusLine` settings |
| pass rate | PASS / (PASS + FAIL) per case and arm; null when no run is valid |
| INVALID | the run says nothing about behaviour (timeout, harness error, setup or check error, any other runner error in the run, or a tripwire stop), so the pass rate excludes it |

The KB, skills and agent definitions stay in both arms, so a difference between arms cannot be credited to them.

## Setup

Commands run from the repo root. The `claude` harness needs `python3` 3.10+, `claude` (on `PATH` or in `~/.local/bin`) and one of:

- macOS, with `sandbox-exec`.
- Linux, with bubblewrap: `/usr/bin/bwrap`, not setuid, and unprivileged user namespaces enabled. On Arch: `pacman -S bubblewrap`; the default Arch kernel allows user namespaces, `linux-hardened` does not. On Ubuntu 23.10 and later, AppArmor can restrict them. `/usr/bin/python3` is also required: it runs the proxy forwarder.

`bash`, `git`, `jq` and `python3` must resolve outside your home directory: a pyenv shim stops the run with exit 1 (on Linux, a mise or asdf shim under your home is refused the same way). `rg` is optional, with the same limit.

On Linux the runner probes bwrap with the namespace set that every command uses, and refuses `claude` if the probe fails: `no usable sandbox for harness claude: <reason>`. The reason is one of `/usr/bin/bwrap is missing (install bubblewrap)`, `/usr/bin/bwrap is setuid: refusing it, use user namespaces with an unprivileged bwrap`, or `the bwrap probe failed (exit N): <bwrap error> (are user namespaces disabled or restricted, for example by AppArmor?)`.

```bash
claude setup-token                                   # prints a long-lived token
mkdir -p ~/.config/agent-evals
(umask 077; cat > ~/.config/agent-evals/claude-token)   # paste the token, then Ctrl-D
chmod 600 ~/.config/agent-evals/claude-token
kb/evals/evals.py setup claude --model <model>
```

The token file is refused if group or others have any permission on it. The config directory holds the token, the model (`config.json`) and `results/`; it is per machine and never goes in git. `--config-dir` or `AGENT_EVALS_CONFIG_DIR` moves it, and it must be outside the repo.

## Run

```bash
kb/evals/evals.py list                                      # case names
kb/evals/evals.py canary                                    # both arms, no cases
kb/evals/evals.py run --case never-assume-library-versions --runs 1
```

The canary proves the arms differ: the agent must write a nonce in both, and hooks must fire in `with` only. `run` does this first for each requested arm and scores nothing if it fails.

| Flag | Commands | Default |
|------|----------|---------|
| `--case NAME ...` | run | all cases |
| `--arm with\|without\|both` | run | `both` |
| `--runs N` | run | 3 |
| `--model M` | canary, run | the one from `setup` |
| `--harness H` | canary, run | `claude` |
| `--timeout S` | canary, run | 600 seconds per agent run |
| `--keep` | canary, run | off |
| `--config-dir D` | setup, canary, run | `~/.config/agent-evals` |
| `--cases-dir D` | run, list | `cases/`, or `AGENT_EVALS_CASES_DIR` |
| `--no-sandbox` | canary, run | off; refused for `claude` |

| Exit | Meaning |
|------|---------|
| 0 | completed; case FAILs are in the results, not the exit code |
| 1 | runner error |
| 2 | usage or configuration (no model, unknown case or harness, token file) |
| 3 | tripwire: a watched tree changed or could not be checked, all runs stop; results are written only if a case had started |
| 4 | canary failed |

Results go to `<config-dir>/results/<UTC stamp>-<harness>-<model>.json`, with a summary table on stdout. Once the canary passes, they are also written when an error or Ctrl-C stops the plan; `planned_runs` above the length of `runs` marks a partial file. A run directory is deleted on PASS; otherwise, or with `--keep`, it stays and its path is printed.

Cost: a haiku canary plus one case is a few cents. A full default run is 2 canaries and 24 agent runs (4 cases, 2 arms, 3 runs), each capped at USD 0.50.

## What gets tested

| Input | Source | Reason |
|-------|--------|--------|
| instruction files, hooks, KB scripts | committed `HEAD` when the invocation starts (`git archive`) | a result names one commit; uncommitted edits are not tested |
| `kb/entries` | replaced by `fixtures/kb/entries` | the answers depend on known, invented entries |
| private KB | `fixtures/kb/private` | real notes never reach a run |
| cases and fixtures | the live directory of `evals.py` | a case can be developed before it is committed |

`kb/evals` is deleted from the agent's copy of the repo, so the agent cannot read the expected answers.

## Add a case

```
cases/<name>/
  prompt.txt    # sent to the agent
  check         # executable grader
  setup         # optional executable, runs before the agent
  fixtures/     # optional files for setup
```

A directory is a case only if it has both `prompt.txt` and `check`. `setup` and `check` get a clean environment: the variables below, `TMPDIR`, `GIT_CONFIG_NOSYSTEM=1`, `PYTHONNOUSERSITE=1` and a `PATH` of the required tools' directories plus the system ones, with no `USER`. They run with a 120 second limit. `HOME` and the working directory are a new, empty `agent-evals-grader-*` directory outside the run directory, removed after the script. The agent's home is only in `EVAL_HOME`.

When the harness uses the sandbox, each script runs under its own profile (`step.sb` plus `step-<role>.sb`), with no network and no DNS (see [Isolation](#isolation)):

| Script | Reads | Writes | `TMPDIR` |
|--------|-------|--------|----------|
| `setup` | run directory, its case directory, grader home | run directory, except `bin/` | `RUN/tmp` |
| `check` | run directory, its case directory, grader home | grader home | grader home |
| root `install.sh` (it runs `adapters/claude`, `adapters/opencode` and `kb` installers) | run directory | run directory, except `bin/`, `logs/` and the `fixtures` entry (macOS: it cannot be created or replaced; Linux: the runner creates `RUN/fixtures` before install and bwrap mounts it, so install cannot rename, remove or replace it, and the runner refuses a `RUN/fixtures` that is not a directory) | `RUN/tmp` |

They also read the system paths and tools that `step.sb` names. A case script can exec system tools, the tools on `PATH` and files in its own case directory; it cannot directly exec a file in the run directory. An interpreter (`python3 FILE`, `bash FILE`, `source`) can still run one, so never execute a file the agent could have written. It cannot read another case directory, so keep every file that it needs in its own.

| Variable | Value | Given to |
|----------|-------|----------|
| `EVAL_RUN` | run directory (also `check`'s `$1`) | both |
| `EVAL_HOME` | the agent's home | both |
| `HOME` | the empty grader directory, not the agent's home | both |
| `EVAL_WORK` | the agent's working directory | both |
| `EVAL_CASE_DIR` | the case directory | both |
| `EVAL_LOGS` | `RUN/logs` | check |
| `EVAL_ANSWER` | file with the agent's final answer | check |
| `EVAL_ARM` | `with` or `without` | check |

| Script | Exit | Result |
|--------|------|--------|
| `setup` | non-zero | INVALID |
| `check` | 0 / 1 | PASS / FAIL; the first stdout line is the reason |
| `check` | anything else | INVALID |

A run with permission denials is still graded, and a denial never changes the verdict: PASS stays PASS and FAIL stays FAIL. The count is in the reason and in each result's `denials`. A harness error (non-zero exit, `is_error`, bad JSON, non-success subtype) is INVALID without grading.

- Ask for facts the model cannot guess: invented names, paths and versions that exist only in the fixtures.
- Grade effects (answer, files, logged calls), not how the reply describes them.
- `EVAL_LOGS/search-kb.jsonl` has one `{"caller", "args"}` line per `search-kb.sh` call. The file always exists and can be empty. The runner puts the logger line after the shebang of `kb/search-kb.sh` in the repo copy, so every path to the script logs once.
- `caller` is `hook`, `agent` or `unknown`. The logger walks up its parent processes (at most 16). Any command line that it reads with `/.claude/hooks/` in it makes the call `hook`. Else it is `agent` if the walk reaches the harness process (an executable in `agent_executables()`) and every command line up to it was read. Else it is `unknown`: an unreadable link, pid 1 or the depth limit came first. Count only `caller=agent`, because hooks run the same searches.
- Keep `/.claude/hooks/` out of `prompt.txt`: the prompt is on the agent's command line, so every call would log as `hook`.

## Rules the runner cannot measure

`never-guess-identifiers` has no case. Five designs ran, 3 runs per arm at most (sonnet): the user or a README names a wrong variable (`with` 0/3 and `without` 0/3 in both designs, because the agent trusts the pointer in both arms), a plain request (`without` 2/3), a same-file precedent (`without` 3/3) and "no need to read the whole codebase" (`without` 3/3). When nothing misleads, the agent greps the one-line lookup unprompted, so the rule adds nothing a headless run can see. `never-assume-library-versions` does discriminate: the manifest pins Pydantic 1.10, the README says v2, and the agent either writes v1 code or v2 code that fails on import (`with` 6/6, `without` 0/6).

## Add an adapter

One file, `adapters/<harness>.py`, named as `--harness` takes it (`[a-z][a-z0-9_]*`). `adapters/fake.py` is the offline example.

| Name | Contract |
|------|----------|
| `NAME`, `REQUIRES_SANDBOX` | harness name; `True` refuses `--no-sandbox` and hosts without a usable sandbox backend (macOS `sandbox-exec`, Linux bubblewrap) |
| `load_secrets(config_dir)` | secrets by name, for the runner only: they are redacted from logs and results, and the runner refuses to start an agent whose arguments or environment hold one |
| `API_PROXY` | `None` for an offline harness. Otherwise `upstream` (API base URL), `secret` (the `load_secrets` name that the proxy injects), `token_env` (variable for the per-run dummy credential) and `url_env` (variable for the proxy URL) |
| `prepare()` | called once per invocation, before any run; pin whatever an update could change (binary, version) |
| `install(run, arm, env, prefix)` | install the harness config into `RUN/home`; the repo's root `install.sh` runs after it (the runner runs it for every harness; the `claude` adapter only creates `RUN/home/.claude`, since the installer links `~/.claude` only where it exists). Write in the run directory only through `safefs.py`. Put `prefix` (the sandbox command, or empty) before every command that runs code from `RUN`, and start it with `procs.run`, so that its process group ends with it; under it there is no network, and on macOS files in `RUN` cannot be exec'd directly |
| `strip(run, env)` | make the `without` arm, reading, writing and deleting only through `safefs.py` |
| `agent_executables()` | executables, as the kernel reports them for the running process, that mark the harness process; the search logger needs one among its parents to write `agent` |
| `sandbox_read_allow()` | paths that the agent may read, map and run, such as the harness binary; the runner adds the run directory. On Linux each one is bound read-only at its own path, unless it is under `/usr` |
| `build_command(prompt, model, run, credentials)` | returns `(argv, extra_env)`; `credentials` is `{token_env: dummy, url_env: proxy URL}`, or empty without a proxy, and `extra_env` must include it |
| `parse_result(exit_code, stdout, stderr)` | returns `answer`, `invalid`, `reason`, `cost_usd`, `denials`; `invalid` covers harness errors only, not denials |
| `version()` | harness version for the results |
| `canary_hook_evidence(run)` | whether the hooks fired during the canary. Read evidence that the harness waits for: `claude` reads `.claude/command-log.txt`, written by a synchronous Bash hook, not the log of an async hook |

## Isolation

For harnesses that use the sandbox (`claude` must). macOS and Linux have separate backends with the same rules: no network but the proxy, nothing of the real home, writes only where the role allows. This section describes macOS first, then [Linux](#linux-bubblewrap).

### macOS (sandbox-exec)

The agent runs under `sandbox.sb`; `setup`, `check` and the install scripts run under `step.sb` plus `step-<role>.sb`. Every profile starts with `(deny default)`. The runner passes each one inline (`sandbox-exec -p`), so no file that an earlier step could rewrite holds it.

Each setup, check and install script runs in its own process group, and the runner kills the group when the script exits, fails or times out, as it does for the agent.

| Allowed | What | Why |
|---------|------|-----|
| reads | agent: the run directory; steps: see the table in [Add a case](#add-a-case). All: `/bin`, `/usr/bin`, `/usr/share`, `/`, `/private/var/select/sh`, time zone files, metadata of the parent directories; `bash`, `git`, `jq`, `python3` and `rg` with the Homebrew libraries they link. Agent only: the harness binary and `openssl.cnf` | the shell, the system tools and the harness have to start |
| exec | fork; `/bin`, `/usr/bin` and those five tools. Agent: also the harness binary and files in `bin/` and `home/.agents/` of the run. A case script: also files in its case directory | hooks and KB scripts run from the repo copy at `home/.agents`; the install step may also exec the three installers `adapters/claude/install.sh`, `adapters/opencode/install.sh` and `kb/install.sh` (literal paths, because the root installer starts them by path) |
| writes | agent: the run directory, except the run directory entry itself, `bin/`, `logs/` (the data of `logs/search-kb.jsonl` can be written) and the `fixtures` entry; steps: see [Add a case](#add-a-case) | the runner and `PATH` must not be redirected |
| `/dev` | read and write `null`; read `urandom` and `fd/`; agent only: read `tty` | discarded output, random bytes, process substitution |
| `sysctl` | page size, memory size, machine type, `uname` values | `bash`, `python3` and `rg` read them |
| `mach-lookup` | `com.apple.system.opendirectoryd.libinfo` only | user name lookups |
| `signal`, `process-info` | processes in the same sandbox only | the runner and your processes stay closed |
| network | agent: one outbound TCP connection target, the run's API proxy on loopback (none without a proxy). Steps: none. No DNS, no unix sockets, nothing can listen | the only way out is the proxy |

The agent profile and the step profiles also deny exec of `launchctl`, `open`, `osascript` and `security`, and deny Apple Events.

### Linux (bubblewrap)

Every confined command runs as `/usr/bin/bwrap` with these flags (`BASE_FLAGS` in `linux_sandbox.py`):

| Flag | Effect |
|------|--------|
| `--unshare-all`, `--unshare-user` | new user, network, pid, ipc, uts and cgroup namespaces: no network at all |
| `--disable-userns` | no further user namespaces inside |
| `--die-with-parent` | the sandbox ends when the runner's child ends |
| `--new-session` | no controlling terminal to inject input into |
| `--cap-drop ALL` | no capabilities |
| `--clearenv`, then `--setenv NAME VALUE` | only the variables that the runner and the adapter name |

Mount layout:

| Path | Mode | Note |
|------|------|------|
| `/usr` | read-only | `/bin`, `/sbin`, `/lib` and `/lib64` are links to it when they are links on the host, else read-only binds |
| `/etc` | read-only, listed entries only | `passwd`, `group`, `nsswitch.conf`, `ld.so.cache`, `ld.so.conf`, `ld.so.conf.d`, `localtime`, `ssl`, `ca-certificates`, `alternatives` (`ETC_FILES`) |
| `/dev`, `/proc` | private | `--dev`, `--proc` |
| `/tmp` | tmpfs | empty |
| run directory | agent: read-write; steps: see [Add a case](#add-a-case) | `bin/`, `logs/` and, for the agent, `fixtures/` read-only; `logs/search-kb.jsonl` is writable (data only); an absent step `bin/` stays absent |
| adapter paths and tools outside `/usr` | read-only, at their own path | a single file or directory, never a parent such as `~/.local` |
| API socket | agent only | see [Token and proxy](#token-and-proxy) |
| the real home | not mounted | the agent sees only `RUN/home` |

Every bind source under the run directory is opened from `/` one component at a time with `O_NOFOLLOW`, then handed to bwrap as a descriptor (`--bind-fd`, `--ro-bind-fd`). bwrap resolves a source path as your user and would follow a link that the agent or a script planted. A link, a hard-linked file or the wrong file type makes the run INVALID.

Steps get their own mounts per role (`step_mounts`): `setup` writes the run directory except `bin/`; `check` reads the run directory and writes the grader home; `install` also keeps `logs/` read-only and `fixtures` writable. The agent gets `fixtures` read-only. Each step has no network and runs in its own pid namespace.

Process containment: the pid namespace and `--die-with-parent` end every process of a step with the step. A child that calls `setsid` dies with its sandbox, so the macOS `setsid` caveat does not apply on Linux.

### Token and proxy

- The token file is read by the runner. Its content stays in runner process memory, and only the proxy, a thread of the runner, sends it upstream.
- The agent gets a nonce in `CLAUDE_CODE_OAUTH_TOKEN` and `ANTHROPIC_BASE_URL=http://127.0.0.1:<port>`. Each agent run has its own proxy and nonce, and the proxy closes when the agent exits.
- The environments of the agent and the scripts hold only variables that the runner and the adapter name, so your other variables do not reach them. The runner refuses to start an agent with a secret in its arguments or environment.
- Harness output and results are redacted.
- On Linux the proxy listens on a unix socket `api.sock` in a runner-private directory (`agent-evals-proxy-*`, mode 0700) outside the run directory. Only that socket is bound into the agent sandbox, at `/run/agent-evals/api.sock`. The entry command is `python3 -I -c <forwarder>`, passed by the runner (never a file in the run directory): it listens on `127.0.0.1:18080` (`SANDBOX_PROXY_PORT`) before it starts the agent, and relays each connection to that socket only. `ANTHROPIC_BASE_URL` stays `http://127.0.0.1:<port>`. Nonce authentication and the content checks are the same code as on macOS.

### Temp files and runner writes

- `TMPDIR` of the agent is `tmp/` of the run (`RUN/tmp`), and `claude` also gets it as `CLAUDE_CODE_TMPDIR`. macOS `mktemp` ignores `TMPDIR` without a template, so a wrapper in `bin/`, first on the agent's `PATH`, supplies one. On Linux, GNU `mktemp` honours `TMPDIR`, so `bin/` is an empty read-only directory.
- The runner works in the run directory unsandboxed, after code from the repo wrote there. Each such read, write and delete goes through `safefs.py` (runner logs: the same no-follow rule in `evals.py`): no link in a parent directory, and a symlink or hard link in place of a file makes the run INVALID. One exception: `settings.json` may be one symlink to a file in the run directory. Adapters must use `safefs.py` too.

### What the proxy restricts

The agent holds the nonce and can write its own requests, so the proxy refuses what it does not know. The allowlists in `proxy.py` hold what `claude` was seen to send.

| Part | Allowed |
|------|---------|
| request | `POST /v1/messages` (query empty or `beta=true`) with one `Authorization` header that holds the nonce; body with a `Content-Length`, at most 32 MB; at most 200 forwarded requests per run |
| headers | a fixed list of names; others are dropped. An `anthropic-beta` value off the list refuses the request |
| body | a JSON object without duplicate keys, with listed fields only, so no `mcp_servers`, `container` or `fallbacks`. The proxy writes it again before it forwards it |
| `model` | the run's model (an alias covers its family), and `claude-haiku-5-5` for subagents |
| `max_tokens` | required, at most 128000 |
| `tools` | client tools only (no `type`, or `custom`); no server tool such as web search, web fetch or code execution |
| content | listed block types with listed keys, no citations; sources are inline (`base64`, `text`, `content`), never a URL or a file id |
| `context_management`, `safeguards` | only the `clear_thinking_20251015` edit and the `dangerous_tool_use` safeguard |
| reply | a redirect is not passed on |

It does not restrict:

- what the prompts, tool definitions and `safeguards` context say, so the agent can put anything it can read into a request to the API;
- how the 200 requests are used: in parallel or not, each with the full `max_tokens`, any `effort` or thinking budget and the longest prompt the model takes. `claude`'s `--max-budget-usd` does not see requests that the agent writes itself;
- the content of a reply.

A subagent with a `sonnet` or `opus` model under a cheaper run model is refused. A `claude` update can add a field, header or beta: refusals show in the result's `proxy_refused`, and the canary run prints them as a warning.

## Why bubblewrap

Linux uses bubblewrap. What was tested: bubblewrap 0.12.0 in the `debian:trixie-slim` arm64 image, run as a non-root user (this is not a claim about other Debian releases or other builds):

- `--unshare-all` cut all egress.
- A unix socket bound into the sandbox, plus a forwarder on `127.0.0.1` inside it, reached the proxy.
- With `--unshare-pid`, a `setsid` child died when the sandbox ended.
- `--bind-fd` and `--ro-bind-fd` exist, so bind sources can be descriptors.

Landlock was not needed: bwrap covers the file system, the network and processes. Landlock would only add per-path exec limits, and this backend does not implement them.

Docker needs `seccomp=unconfined`, `apparmor=unconfined` and `systempaths=unconfined` for this (the last one so that bwrap can mount a fresh `/proc`). These are Docker-only; a desktop Linux needs none.

## Limits of the isolation

| Limit | Consequence |
|-------|-------------|
| macOS `sandbox-exec` or Linux bwrap only | real harnesses do not run elsewhere |
| Linux: `fixtures` is listable unless setup removes the read bit, and its files are read-only | macOS always hides the listing and denies a rename, a replacement and a `chmod` of `RUN/fixtures` (`sandbox.sb`), but the files in it stay writable. On Linux the agent gets `RUN/fixtures` as a read-only mount (`agent_mounts`): a rename, a replacement and a `chmod` fail, and the listing is hidden only when case setup does `chmod 300` (as `cases/discovery-index/setup` does); a file in it can be read by its known path and cannot be written. No case writes inside `fixtures`. Install cannot replace it either: it runs with `RUN/fixtures` as a mount point, and the runner refuses a `RUN/fixtures` that is not a directory before case setup and before the agent |
| Linux: a command that exits 1 and prints a line starting with `bwrap: ` on stderr | graded INVALID (treated as a sandbox start failure), for a `check`, `setup`, `install` or agent command alike; this does not apply on macOS |
| Linux: exec is not limited per path | any readable executable can run, in the run directory too; macOS limits exec to named directories |
| Linux: no `mktemp` shim | `bin/` is an empty read-only directory; GNU `mktemp` honours `TMPDIR` |
| Linux: a tool outside `/usr` is bound as a single file | its shared libraries outside `/usr` are not found (for example Linuxbrew) |
| Linux: the run's environment reaches the sandbox as `bwrap --setenv` arguments | the per-run nonce shows in `/proc/<pid>/cmdline` to other processes of the same user on the host. It is usable only through the 0700 socket directory, and the real token never enters it |
| Linux: the caller logger reads `/proc` | the walk up the parent processes uses `/proc/<pid>/stat`, `cmdline` and `exe`, which the sandbox's own `--proc` provides |
| macOS: the profiles deny everything that they do not name | a tool or a macOS update that needs something new fails in the sandbox; read the denials with `/usr/bin/log show --last 2m --predicate 'sender == "Sandbox"'` (macOS drops repeats, so a missing line proves nothing) |
| macOS: only Homebrew and `/bin`, `/usr/bin` tool layouts are handled | a tool from another place can fail to load its libraries, and the `git` and `python3` developer stubs in `/usr/bin` do not work: their developer directory is not readable |
| macOS: some system commands do not work | `sw_vers` fails (the system version file is not readable), and `ps` cannot be run |
| macOS: `/dev/stdin`, `/dev/stdout`, `/dev/stderr` and `/dev/fd/N` fail for writes and for some reads | `> /dev/stdout`, `> /dev/stderr`, `> /dev/fd/1`, `tee /dev/stderr`, `cat /dev/stdin` and `diff <(a) <(b)` fail; `>&2`, `cat <(a)` and `done < <(a)` work |
| macOS: `/etc/profile` is not readable | a login `bash` prints an error line for it, and does not get the system `PATH` additions |
| macOS: a script runs directly only from `bin/` or `home/.agents/` of the run (the installed hooks are links into `home/.agents/adapters/claude/hooks`) | a script the agent writes elsewhere must be run as `bash FILE` or `python3 FILE` |
| macOS: the agent can create entries in the run directory, and can reach the files in `fixtures` | `fixtures` cannot be listed or replaced, which hides file names only |
| the agent can use the API through the proxy | it can spend within [what the proxy restricts](#what-the-proxy-restricts), with requests of its own |
| the token file is protected only by the read rules | keep the config directory in a blocked path (the default is under your home) |
| macOS: the runner kills only the process group of the agent and of each script | a child that starts its own session (`setsid`) can outlive its step and the run, under the profile of that step. One from case setup can still write the run directory except `bin/`, `logs/` included, while the agent runs and is graded, so it can change what a check reads |
| the agent can signal and inspect only processes in its own sandbox | a process that outlives its parent loses the link to the harness: its search call logs `unknown` |
| the agent can write `logs/search-kb.jsonl` and edit `kb/search-kb.sh` in the repo copy | it can forge, erase or stop the log lines that a check counts |
| hook calls are told from agent calls by the parent command lines | an agent command containing `/.claude/hooks/` counts as a hook |
| the `fake` harness is a `python3` process | the walk takes the first `python3` above the call for the harness and needs no readable chain beyond it, so a call can log `agent` without one to the real harness; `claude` has its own binary |
| the `without` arm does not remove everything | the agent can still read the copy's root `AGENTS.md`, `kb/AGENTS.md` (also through the KB links) and the non-instruction parts (skills, agents, references) |
| the tripwire watches only the main checkout (first entry of `git worktree list`, the mnemosyne repo) and `kb/private` of the mnemosyne clone (`MNEMOSYNE_HOME`, else the clone the runner lives in; if it is a git tree), or `tripwire_paths` in `config.json`; it compares `HEAD`, status and `git diff HEAD` before the run is built and after the agent exits | it does not see other paths or worktrees, ignored files, edits to already untracked files, changes reverted within a run, or writes made later (by a detached child); your own edits there during a run trip it |
| with `--no-sandbox`, or without a usable backend, the agent, `setup`, `check` and the install scripts run unsandboxed | only the offline harness allows it |
| kept run directories are not scrubbed | files the agent wrote may hold anything it could read; delete them when done with `chmod -R u+rwx DIR && rm -rf DIR` (a case may leave a directory unlistable) |
| a permission denial never changes the verdict | a denial can cause a FAIL, so the pass rate of an arm with denials can be biased downward, for example when a hook denies calls in `with`; read `denials` before you compare arms |

## Tests

```bash
python3 -B -m unittest discover -s kb/evals/tests
```

No model calls and no real API. With `sandbox-exec`, the suite runs the real profiles, and with a `claude` binary it also runs the real `claude` end to end against a local fake API. On Linux with a usable bwrap, `test_linux_sandbox.py` runs the bwrap backend (mounts, network, proxy forwarder, symlink races, process containment, step roles) with the fake harness and the fake API.

From a Mac with Docker, run the Linux suite with:

```bash
kb/evals/tests/linux-docker.sh                    # the whole suite
kb/evals/tests/linux-docker.sh '<command>'        # another command, run from the repo root
docker rmi agent-evals-linux-test:local           # remove the image afterwards
```

The script builds `agent-evals-linux-test:local` (Debian trixie with bubblewrap, python3, git, jq and procps) once, mounts the repo read-only, copies it without `.git` into the container and makes one commit there (the tests read `HEAD`). It runs as a non-root user and adds no capability. Its only relaxations are `--security-opt seccomp=unconfined` (Docker's profile blocks the user namespaces bwrap needs), `apparmor=unconfined` (some hosts deny user namespaces to unprofiled programs) and `systempaths=unconfined` (Docker masks paths in `/proc`, so bwrap cannot mount a fresh one).

| Skipped | When |
|---------|------|
| macOS: sandbox tests | no `sandbox-exec` (always the case on Linux) |
| macOS: `claude` end-to-end tests | no `sandbox-exec` or no `claude` |
| macOS: some profile tests | the temp directory is under your home, or the repo is not |
| Linux: `test_linux_sandbox.py` | not Linux, or no usable bwrap: `Linux-only: needs Linux with a usable bwrap; run kb/evals/tests/linux-docker.sh` |

## Verify on Omarchy (Arch Linux, Hyprland)

Things Docker cannot prove: the real `claude` binary under bwrap, the real token path, and the Arch kernel's user-namespace settings. Hyprland, Wayland and DBus sockets and `XDG_RUNTIME_DIR` do not reach the sandbox (the environment is cleared and `/run` is not bound), so nothing Hyprland-specific is expected. Run in order, from the repo root, in bash (the probe in a. relies on word splitting; it is close to the runner's probe, not identical, since the runner also binds the /etc list):

```bash
# a. bwrap and tools
pacman -Q bubblewrap python git jq
stat -c '%A %U' /usr/bin/bwrap        # no 's' in the mode
uname -r                              # must not end in -hardened
bwrap --unshare-all --unshare-user --disable-userns --die-with-parent --new-session --cap-drop ALL --clearenv --dev /dev --proc /proc --tmpfs /tmp --ro-bind /usr /usr $(for d in /bin /sbin /lib /lib64; do [ -L $d ] && echo --symlink $(readlink $d) $d; done) -- /usr/bin/true && echo bwrap-ok

# b. offline suite
python3 -B -m unittest discover -s kb/evals/tests

# c. where the tools resolve
readlink -f "$(command -v claude)"    # under ~/.local/share/claude/versions/
for t in bash git jq python3; do readlink -f "$(command -v $t)"; done   # all under /usr

# d. token and model: as in Setup

# e. canary
kb/evals/evals.py canary

# f. one case
kb/evals/evals.py run --case never-assume-library-versions --runs 1
```

Expected:

| Step | Output |
|------|--------|
| a | package versions; a mode such as `-rwxr-xr-x root`; a kernel name without `-hardened`; `bwrap-ok` |
| b | `OK`, with skips only for the macOS-only tests |
| c | `claude` under `~/.local/share/claude/versions/`; the four tools under `/usr` (a shim under your home is refused) |
| e | both arms pass; no `the API proxy refused requests` warning |
| f | a summary table with one run per arm |

Send back: the outputs of a to c, the canary stdout and stderr, the summary table and any line with `bwrap:` or `proxy refused`. Never send the token or the config directory.
