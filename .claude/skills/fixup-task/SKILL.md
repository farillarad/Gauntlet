---
name: fixup-task
description: Do one numbered task from docs/FIXUP_PLAN.md, for example "/fixup-task 6". Use when Farill asks for the next Gauntlet fixup task.
argument-hint: [task-number]
disable-model-invocation: true
---
Do task $ARGUMENTS from `docs/FIXUP_PLAN.md`, and only that task.

1. Read task $ARGUMENTS in `docs/FIXUP_PLAN.md`, the Status section of `CLAUDE.local.md`, and only the files the task touches.
2. Present a plan: the files to change, the tests to add, and anything outside those files with the reason. Ask any blocking question, then wait for approval.
3. Make the edits. Ask before each edit to `server/src/store/runStore.ts`.
4. Run the checks in the verify skill.
5. Finish with at most 6 bullets on what changed and why, then use the commit-prep skill. Update the Status section of `CLAUDE.local.md`. Don't run git.
