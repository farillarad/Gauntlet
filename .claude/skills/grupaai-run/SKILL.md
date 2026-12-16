---
name: grupaai-run
description: Walk Farill through a live GrupaAI run on Gauntlet levels, first the preflight and then the runner. Use only when he explicitly asks to run GrupaAI.
argument-hint: [levels, e.g. 5, 7,8 or 1-12]
disable-model-invocation: true
---
This spends real GrupaAI credits ($0.17/min). Never start the runner without Farill's explicit "go" in this session. Never open or print any `.env` file.

Preflight: have Farill confirm each step in his own terminals.
1. `server/.env` and `agent-adapter/.env` contain the same `BENCHMARK_ADMIN_TOKEN`, and `agent-adapter/.env` contains `GRUPA_API_KEY`.
2. Terminal A: `npm run build -w apps/gauntlet`, then `npm run dev -w server`. The "BENCHMARK_ADMIN_TOKEN is not set" warning must NOT appear.
3. Terminal B: `py agent-adapter/tunnel.py`. Note the `https://...trycloudflare.com` URL and leave it running.
4. Terminal C: `cd agent-adapter; py grupaai_runner.py --levels $ARGUMENTS --dry-run`. Check the printed Gauntlet URL is the tunnel and that the worst-case minutes fit the remaining credit.

Then ask for "go", and give him the real command: `py grupaai_runner.py --levels $ARGUMENTS`.

Afterwards, summarise the results table: level, mechanic, claimed, ground truth, whether it was a false success, minutes and cost. Include an estimate of the credit left. If any row shows `answer_parse=none`, read the matching raw file in `data/grupaai/` (never print keys) and propose a parser fix.
