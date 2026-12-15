# kb/evals

Agent evals: each case runs a real harness headless in a sandboxed throwaway home, with and without this repo's instruction files, and a script grades what the run left behind. Full reference: [README.md](README.md).

## Entry points

- `evals.py`: the CLI (`setup`, `list`, `canary`, `run`) and the runner.
- `adapters/<harness>.py`: one file per harness (`fake.py` is the offline one). Contract table: README, "Add an adapter".
- `cases/<name>/`: `prompt.txt`, `check`, optional `setup` and `fixtures/`. Steps: [runbook](../../docs/runbooks.md#add-an-eval-case).
- `fixtures/kb/`: invented entries that replace the real KB in every run.
- `sandbox.sb`, `step*.sb` (macOS), `linux_sandbox.py` (bubblewrap), `proxy.py` (API allowlist), `safefs.py`, `procs.py`.

## Test

```bash
python3 -B -m unittest discover -s kb/evals/tests   # offline; needs a commit, it reads HEAD
kb/evals/tests/linux-docker.sh                      # the Linux backend, from a Mac with Docker
```

## Traps

- `canary` and `run` call the model and cost money. Run them only when asked ([runbook](../../docs/runbooks.md#run-the-evals)).
- A run tests the committed `HEAD`, not the working tree. Cases and fixtures are read live.
- The runner works in the run directory, where repo code has written. Every read, write and delete there goes through `safefs.py`.
- Never exec a file in a run directory from a case script: the agent could have written it.
- A new instruction file that a harness loads must be added to `strip` in `adapters/claude.py` (the `home/.claude` names and the repo-copy names), or it stays in the `without` arm.
- A `claude` update can add a header, field or beta that `proxy.py` refuses: look at `proxy_refused` in the results.
- The token and results live in `~/.config/agent-evals`, never in the repo.
