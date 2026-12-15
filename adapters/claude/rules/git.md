# Git Rules

## Plain `git` vs `git -C`

- CWD is the repo: plain `git status`, `git add`, `git commit`. `git -C <path>` there is noise.
- CWD elsewhere: `git -C <path> ...`.
- No `cd` chaining: use `git -C <path>` or a subshell `(cd path && git ...)`.

## Commits

Check status and diff before you commit. Pass the message through a heredoc and end it with the attribution line the harness gives.

## Worktrees: check whenever a branch is mentioned

Trigger: any branch name, "our branch", "the feature branch", a diff or review request ("what did we change", "show me the diff"), or "continue work on X".

1. Run `git worktree list` first, before you act on any branch.
2. If worktrees exist, find the one that holds the branch (the branch name is the clue).
3. Diff, read, edit and commit from that worktree, not the main tree.

Reason: feature branches usually live in worktrees. The main tree returns wrong or empty results, or you edit the wrong checkout.

## Worktree cleanup

A worktree is removable when it is clean (no changes, no untracked files) and merged: HEAD reaches the default branch through a merge's side parent. A HEAD on the first-parent line (the tip, or a stale start point) has no commits of its own, so Git alone does not prove it is merged: a merged PR does. Aaron's standing permission: remove those without asking, with `git worktree remove <path>`, then `git branch -d <branch>` (never `-D`, never `--force`), then `git worktree prune`. Never leave a clean, merged worktree behind.

- `git worktree remove` also deletes ignored files: check `git status --ignored` for anything worth keeping.
- Do it when a PR merges and when the SessionStart hook `stale-worktrees-suggest.sh` lists them. A gone upstream, or a squash, rebase or fast-forward merge, is no proof by itself: run `gh pr list --state merged --head <branch>`; remove if it shows a merged PR, else ask.
- Ask first for dirty, unpushed or unknown ones. Never remove the current session's worktree or the main checkout. KB: `remove-merged-clean-worktrees`.
