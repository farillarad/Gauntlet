---
name: verify
description: Run Gauntlet's checks (server tests, typechecks, gauntlet build, Python compile) and report pass or fail briefly. Use after code changes and before preparing a commit.
allowed-tools: Bash(npm test *), Bash(npx tsc *), Bash(npm run build *), Bash(npx tsx --test *), Bash(py -m py_compile *)
---
Run these from the repo root. Stop and report at the first failure.

1. `npm test -w server`
2. `npx tsc --noEmit -p server`
3. Only if `apps/scoreboard/` changed: `npx tsc -p apps/scoreboard/tsconfig.json`
4. Only if `apps/gauntlet/` or `shared/` changed: `npm run build -w apps/gauntlet`
5. Only if `scripts/` or `apps/scoreboard/` changed: `npx tsx --test scripts/results.test.ts`
6. For each changed `.py` file: `py -m py_compile <file>`

Report one line per check (pass or fail, with test counts). On a failure, show only the relevant error lines (20 at most), not the full log.
