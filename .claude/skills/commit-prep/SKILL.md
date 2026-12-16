---
name: commit-prep
description: Prepare, but never run, the git commands for the current changes. Use when a task is finished and Farill is ready to commit.
allowed-tools: Bash(git status *), Bash(git diff *)
---
Never run `git add`, `git commit`, `git push`, or any other command that changes git state.

1. Run `git status --short` and `git diff --stat`.
2. Flag anything that must not be committed: any `.env` file, keys or tokens in a diff, `PROJECT_CONTEXT.txt`, `docs/`, `gauntlet-logo.png`, `CLAUDE.local.md`, or anything under `data/`.
3. Give Farill one PowerShell code block containing:
   - `git add` with exact paths. Name new files explicitly; use `git add -u` only if every change is to an already-tracked file.
   - `git commit -m "<area>: <what changed>"`
   - `git push`
