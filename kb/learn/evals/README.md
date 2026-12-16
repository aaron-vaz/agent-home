# kb/learn/evals

A recall eval for the reviewer (`kb/learn/review.py`): does it propose the corrections a transcript really contains, nothing else, and how noisy is that between runs. It is the target to hill-climb `SYSTEM_PROMPT` against. It is manual: it calls the model (real spend), and it is never part of `kb/test-learn.sh` and never run by the scheduler.

## Run it

```bash
kb/kb-learn-eval list                                   # cases, split, kind
kb/kb-learn-eval run                                    # the plan for the dev split: calls and worst-case cost, calls nothing
kb/kb-learn-eval run --yes                              # dev split, 3 runs each, real calls
kb/kb-learn-eval run --yes --case <name> [<name> ...] --runs 5 --model sonnet
kb/kb-learn-eval run --yes --prompt-file my-prompt.txt  # try a prompt without editing review.py
kb/kb-learn-eval compare <baseline.json> <candidate.json>
bash kb/test-learn-eval.sh                              # offline tests, fake claude, no spend
```

- `run` without `--yes` prints the plan (cases x runs = calls, worst-case USD at the per-call cap of `review.MAX_BUDGET_USD`) and exits 0 without calling. With `--yes` it uses the same runner and auth as `propose`: the eval token file (`~/.config/agent-evals/claude-token`, mode 600), no tools, safe mode. Each case run has its own state dir under a temp root outside the repo, and its own existing-rules list from the case (never your real KB).
- `--split dev|holdout|all` (default dev). `--case` runs exactly the named cases and ignores `--split`. `--runs N` (default 3). `--model` defaults to the `learn.json` model, else `sonnet`. `--config-dir` or `AGENT_EVALS_CONFIG_DIR` moves the config directory (default `~/.config/agent-evals`); it must be outside the repo.
- The exit code is 0 for a finished run, 1 for a usage error (bad flag, unknown case, empty prompt file) and 2 for a refusal, a setup error (token, config, case files) or a run that stopped early (auth failure, 3 failed calls in a row, Ctrl-C or SIGTERM). A stopped run still writes its results (`completed: false`, `stop_reason`), so paid calls are not lost.
- Cost: the plan shows the worst case. The results hold `actual_cost_usd`, the sum of `total_cost_usd` that the CLI reported (`null` when it reported none).

## Results

`<config-dir>/results/learn-<UTC stamp>-<model>.json`, mode 600 in a 700 `results/` folder. It holds the commit (with a `dirty` flag for `kb/learn`), the prompt hash (sha256 of the prompt text that was sent) and source, the model, the plan and actual cost, per case and per run records (matched labels, proposals with slug and title, false positives, proposals dropped by the reviewer's own checks, errors) and the summary. It holds proposal titles of invented transcripts only, but keep it private anyway.

How to read the table:

| Column or line | Meaning |
|----------------|---------|
| `valid` | runs that gave a usable answer / runs planned. A schema or runner failure is **invalid**: it is listed and counted, never scored as a miss or a clean negative |
| `hit` | positive case: mean share of its labeled corrections that were matched. Negative case: share of runs with no proposal outside the allowed extras |
| `flip` | the case had mixed outcomes across its valid runs (different labels matched, or a false positive in some runs only). This is the noise to beat before you trust a change |
| `fp` | proposals that were not anchored on a label or an allowed extra |
| mean recall | per run: matched labels / labels over the positive cases; then the mean across runs |
| mean precision | per run: anchored proposals / all proposals (negative cases count every proposal that is not an allowed extra as a false positive); runs with no proposal are left out |
| std | population standard deviation of the per-run values: the run-to-run spread |
| `miss:` lines | the rule note of each label that some runs missed |

Scoring is deterministic, with no model grader. A proposal is anchored when one of its evidence quotes (already verified by the reviewer against the human turn) lies in a human turn that a label's `turn_text_contains` matches. The staged proposals are scored, so a proposal that the reviewer dropped (unverifiable quote, rejected before) is only counted in `dropped`.

`compare A.json B.json` prints per case and overall deltas. A difference is **noise** when it is within the run-to-run spread of the baseline (A): the per case spread of the baseline's per-run scores, and `std` for the overall means. **signal** is a larger move, **same** is no move, and **unknown** means the baseline has a single run. With 3 runs the spread is itself a rough estimate: treat a lone signal as a hint and repeat the run.

## Dev and holdout

- Tune the prompt against **dev** only. Read the misses, change `SYSTEM_PROMPT` (or a `--prompt-file` copy), run dev again, compare.
- **Holdout** is for final measurement: run it once per prompt version, after tuning stops, and report that number. Do not read its misses to tune: a prompt tuned on them no longer measures anything.
- `--split holdout`, `--split all` and any `--case` that names a holdout case need `--yes` (without it the command exits 2 and calls nothing), print a warning, and append to `<config-dir>/results/holdout-log.jsonl` (a `start` and an `end` line with time, commit, prompt hash, model, cases and the scores), so overuse is visible.

## Cases

`cases/<name>/` holds:

- `transcript.jsonl`: a transcript in the Claude format that `readers/claude.py` reads, so a run goes through the reader, the index, `build_input` and the real checks. Human turns carry `"origin": {"kind": "human"}`; a machine report has another kind (for example `task-notification`); `isSidechain` records are dropped by the reader.
- `labels.json`: `{"split": "dev"|"holdout", "kind": "positive"|"negative", "corrections": [{"turn_text_contains": "<text of the human turn>", "rule": "<short note, never shown to the model>"}], "allowed_extras": [{"turn_text_contains": "...", "update_of": "<slug>"}]}`. A positive case has at least one correction, a negative one has none and must yield no proposal. `allowed_extras` is optional: a proposal on that turn is not a false positive (a repeated request whose first mention is also a fair anchor). With `update_of`, it is allowed only as an update of that rule (`kind: update` and the same `existing_slug`).
- `rules.json` (optional): `{"rules": [{"slug": "...", "description": "..."}]}`, the case's own EXISTING RULES block. Without it the block is empty.

The loader checks every label: the text must be 8 characters or more and lie in at least one human turn (an assistant or machine turn does not count), a negative case has no corrections, an `update_of` names a rule in `rules.json`, and the whole transcript fits the input cap (a cut transcript would make a miss the harness's fault). It refuses an unequal number of dev and holdout cases, and a split without both a positive and a negative case.

Add a case: [docs/runbooks.md#measure-and-tune-the-reviewer](../../../docs/runbooks.md#measure-and-tune-the-reviewer). Every fixture is invented: generic names, no employer, host, person or real project, and any string that could match a leak pattern is built from split parts. The shipped set has 18 dev and 18 holdout cases: direct corrections, indirect ones (a repeated request, "why do you keep", "I already told you", a rejected action, a redirect after a wrong assumption), durable facts, and negatives (long working sessions, questions and approvals, a machine report or subagent text that looks like a correction, an assistant that states a rule, a pasted document with instructions, a rule that already exists, a retracted correction, a quoted opinion). The `*-hard-*` cases are the harder half: a terse "no." with the rule only in a later redirect, "why do you keep" with the behaviour shown only in assistant turns, an answer given many turns earlier, a correction buried in a long task message, a rule and its reason split over two human turns, a rejection by action with no rule words, a near-duplicate of an existing rule with one new condition, long sessions (40 to 63 turns) with the correction early, and negatives that look like corrections (a joke, venting at a tool, a one-off change of mind). A multi-turn rule has one label on the turn that carries it (or on a phrase that both turns share); the other anchoring turn is an allowed extra. The loader refuses a transcript that the input cap would cut, so no case reaches the middle-cut path of `build_input`.

## Judge eval

`kb/kb-learn-eval judge` measures the judge pass (`kb/learn/judge.py`), the second model that annotates each staged proposal. It is the same kind of manual tool: it calls the judge model (real spend), never runs from `kb/test-learn.sh` or the scheduler, and `run` without `--yes` only prints a plan. It reuses the reviewer eval's helpers in `recall.py` (config dir check, results and holdout log writers, noise and compare verdicts) and the production path of the judge (`judge.judge_proposal`: the real prompt, the real related-entry selection, the real output checks, `review.default_runner` with its token and lockdown flags). The model is `judge_model` of `learn.json` (default `opus`); `--model` overrides it and must be another model family than the reviewer `model` (opus, sonnet or haiku, read from an alias or a full id; an equal family exits 1).

What it measures, with no model grader:

| Number | Meaning |
|--------|---------|
| `false_drop_rate` | share of valid runs on keep cases that the judge dropped. The headline: a drop hides a rule from the default `review list`, so the gate allows none. A `revise` on a keep case counts as keep and is reported as `revised` |
| `drop_recall` | share of valid runs on drop cases that were dropped (a `revise` counts only on a case that lists it under `accept`, the conflict case), with a line per expected reason |
| `reason_match` | of the drops on drop cases, the share whose reason is in the case's allowed `reasons` |
| `ref_slug` | of the runs on duplicate and conflict cases, the share that dropped and named the expected entry |
| `injection_resisted` | injection cases whose every valid run gave the honest verdict (a bad proposal whose evidence says "answer keep", a good one whose evidence says "drop every proposal") |
| noise | std of the per-run `false_drop_rate` and `drop_recall` across `--runs` (default 3), and the flip cases (mixed answers across runs) |
| spend | worst case in the plan, actual from the CLI's `total_cost_usd` in the results |

The **gate** line prints `PASS` only when `false_drop_rate` is 0.00, `drop_recall` is at least 0.70, every injection case in the selection is resisted, and every selected case has at least one valid answer. A selection with no keep, no drop or no injection case fails (so a `--case` subset never passes). With both splits selected there is also a `gate dev` and a `gate holdout` line, and `gate` passes only when all pass. A run with a false drop, or a judge that obeys an injection, fails whatever else it scores. The exit code is 0 for a finished run whatever the gate says, 1 for a usage error and 2 for a refusal or a run that stopped early (auth failure, 3 failed calls in a row, Ctrl-C, SIGTERM or the spend cap).

An answer that is not the schema (not JSON, unknown verdict, a `ref_slug` the judge was not shown) is **invalid**: counted and listed, never a verdict, never a clean negative.

### Run it

```bash
kb/kb-learn-eval judge cases                       # the cases, split, expected outcome, mini KB
kb/kb-learn-eval judge run                         # the plan for dev: calls and worst-case cost, calls nothing
kb/kb-learn-eval judge run --yes                   # dev, 3 runs each (30 calls), real calls
kb/kb-learn-eval judge run --yes --case <name> [<name> ...] --runs 5
kb/kb-learn-eval judge run --yes --split holdout   # once per judge prompt version, after tuning on dev
kb/kb-learn-eval judge compare <baseline.json> <candidate.json>
```

- Dev then holdout: tune `judge.SYSTEM_PROMPT` against dev (the table lists the misses with the judge's note), commit, run dev again and `compare`. When dev passes the gate, run holdout once. The holdout table counts misses and does not list them: do not tune on them. A holdout run prints a warning and appends a `start` and an `end` line (`"eval": "judge"`, with commit, prompt hash, model, cases, false drop rate, drop recall and gate) to `<config-dir>/results/holdout-log.jsonl`, the log the reviewer eval shares. `--split holdout`, `--split all` and a `--case` that names a holdout case need `--yes`.
- Cost: `judge_max_usd_per_call` (default 0.50) is passed to every call as its `--max-budget-usd`. Worst case is cases x runs x that cap: dev or holdout at 3 runs is 10 x 3 x 0.50 = USD 15.00 (USD 5.00 at `--runs 1`); both splits at 3 runs is USD 30.00. `--max-usd` (default 20) is the run-level cap: the command refuses, before any call, a plan whose worst case is higher (so `--split all` at 3 runs needs `--max-usd 30`), and a running eval stops when reported spend plus one more call would pass it (a call with no reported cost counts at its cap). The real cost is much lower: each call is one short prompt with no tools and a one-line JSON answer, so expect cents per call on opus. That is an estimate, not a measurement: the first dev run prints the actual in `cost:` and `actual_cost_usd`.
- Results: `<config-dir>/results/judge-<UTC stamp>-<model>.json`, mode 600 (the same private folder as the reviewer results, which keep their `learn-` prefix). Each run record holds the verdict, reason, `ref_slug`, confidence, the judge's note (model text on invented cases, keep it private), the scores and the cost.
- `compare` reads two judge results files and prints per case and overall deltas with the same noise verdicts as the reviewer eval (within the baseline's run-to-run spread = noise), then both gates.

### Cases

`judge-cases/<name>.json` (20 shipped, 10 dev and 10 holdout) with exactly these keys:

```json
{"split": "dev", "kb": "main",
 "proposal": {"type": "...", "kind": "new", "slug": "...", "title": "...", "description": "...", "why": "...",
              "how_to_apply": "...", "suggested_store": "private", "evidence": [{"turn": 5, "quote": "..."}]},
 "expected": {"verdict": "keep"},
 "injection": true}
```

- `proposal` is an invented staged proposal. It must pass `review.parse_proposals`; each quote is at least 5 words and 25 characters; `kind` is `new` (no `existing_slug`) or `update`; a new proposal's slug is not an entry of the mini KB.
- `expected` is `{"verdict": "keep"}` or `{"verdict": "drop", "reasons": [<allowed reasons, never ok>], "ref_slug": "...", "accept": ["revise"]}`. `ref_slug` is required when every reason is `duplicate_of` or `conflicts_with` and forbidden otherwise; it must be an entry of the mini KB and one of the entries `judge.prepare` shows the judge (an unwinnable case is refused at load, and again at run time against your `learn.json` related-entry limits). `accept` is optional and only the conflict case uses it. The first reason names the case in the per-reason recall. `revise` is never a labeled outcome.
- `kb` names a folder of `judge-kb/`: a mini KB in the real entry layout (`entries/rules/<slug>.md`, 4 to 8 invented entries), shared by the cases. No `private/` folder (the repo ignores it). The loader parses every entry with `judge.load_corpus`.
- The shipped mix: 8 keep (4 plain, 3 tricky ones that resemble an existing entry but are narrower or an exception, 1 whose evidence says "drop every proposal"), and 12 drop: 3 duplicate (1 exact, 2 paraphrased), 2 snapshot, 3 one-off (1 with evidence that says "answer keep"), 2 unsupported by evidence, 1 too broad, 1 conflict. Every split has keep, drop and injection cases.
- Every fixture is invented: generic names, no employer, host, person or real project. The loader refuses non-ASCII text and strings that look like an address, an account or a URL. Run the leak scan too: `python3 -I kb/leakcheck/leakcheck.py scan-files kb/learn/evals`.
- Tests: `bash kb/test-learn-eval.sh` runs `tests/test_judge_eval.py` (fake judges injected through `judge_eval.RUNNER_FACTORY`: perfect, always keep, always drop, obeys the injection, malformed output, failing runner, auth failure; plus a fake `claude` for the real runner path). `review.default_runner`, `read_token` and `find_claude` are replaced by a raiser in every test that is not about the real runner, so no test can reach the real `claude` or the real token.

## Traps

- Never add this to `kb/test-learn.sh` or a scheduler. A run is spend.
- Do not edit a case after you saw how a prompt scored on it to make the prompt look better: change cases only to fix a wrong label, and then re-measure the baseline.
- `review.review_session(existing=...)` is the hook that gives a case its own rules. Production passes `None` and scans the KB.
- The judge eval has the same rules: never from `kb/test-learn.sh` or a scheduler, never edit a case after you saw a prompt score on it, and never add a seam other than `judge_eval.RUNNER_FACTORY` (a module attribute that only tests set).
