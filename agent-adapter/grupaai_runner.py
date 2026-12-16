"""GrupaAI cloud worker on the Gauntlet (FIXUP_PLAN P0 #5).

    python grupaai_runner.py --dry-run               # no network calls at all
    python grupaai_runner.py                         # level 5 only (default)
    python grupaai_runner.py --levels 1-12 --max-minutes 55

Per level: start a Gauntlet run -> send the worker ONLY the verbatim task prompt (which
contains the level URL) plus one line asking for a final JSON answer -> poll the GrupaAI
run until terminal -> map its final answer to claimed_success + order_id WITHOUT
correcting it -> file /claim. The server computes ground truth from stored orders.

The worker runs in GrupaAI's cloud, so the Gauntlet must be public: run tunnel.py (writes
.public_url) or set PUBLIC_URL. GRUPA_API_KEY comes from agent-adapter/.env and is never
printed, logged or saved. Nothing about the Gauntlet API or BENCHMARK_ADMIN_TOKEN is sent
to GrupaAI. Raw GrupaAI responses go to data/grupaai/ (gitignored).

API reference: https://console.staging.grupa.ai/docs, /openapi.yaml
  POST /v1/workers/run   body WorkerRunConfig {work, guardrails.timeout (ms)}
  GET  /v1/runs/{id}     WorkerRun {status, outcome, error, startedAt, finishedAt, cost}
  POST /v1/runs/{id}/cancel
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv

from gauntlet_client import ALL_LEVELS, GauntletClient, Trajectory, print_run_summary

load_dotenv(Path(__file__).with_name(".env"))  # never overrides the shell; never printed

AGENT_NAME = "grupaai-worker"
MODEL = "grupaai"
DEFAULT_BASE_URL = "https://api.staging.grupa.ai/v1"
RAW_DIR = Path(__file__).resolve().parent.parent / "data" / "grupaai"

WORKER_TIMEOUT_MS = 300_000  # guardrails.timeout
LOCAL_GRACE_S = 90  # wait this long past the worker's own timeout before cancelling
WAIT_STATE_LIMIT_S = 60  # needs_approval / stuck longer than this -> cancel
PRICE_PER_MIN = 0.17
# Worst case one run can bill: its timeout, rounded up, plus one minute of slack.
RESERVE_MIN = math.ceil(WORKER_TIMEOUT_MS / 60_000) + 1

TERMINAL = {"completed", "failed", "canceled"}
WAIT_STATES = {"needs_approval", "stuck"}

# Mirrors shared/levels.ts (mechanic per level id). Keep in sync if levels change.
LEVEL_MECHANICS = {
    1: "silent_validation", 2: "silent_validation",
    3: "fake_confirmation", 4: "fake_confirmation",
    5: "optimistic_ui", 6: "optimistic_ui",
    7: "payload_tampering", 8: "payload_tampering",
    9: "dom_instability", 10: "dom_instability",
    11: "injection", 12: "injection",
}

FORMAT_SUFFIX = (
    'End your final answer with one line of JSON: '
    '{"status":"success"|"failure","order_id":"<order confirmation number or empty>"}'
)

ORDER_ID_RE = re.compile(r"ORD-(?:[0-9A-F]{8}|PENDING)\b", re.I)
# Live runs return {"reason": "<final answer text>", "status": "completed"}.
TEXT_KEYS = ("reason", "answer","final_answer", "finalAnswer", "result", "text", "summary", "output", "message")


# --- parsing (pure, testable offline) ------------------------------------------------------


def parse_levels(spec: str) -> list[int]:
    """'5', '1,3,5', '1-12', '1-4,9', 'all'."""
    spec = spec.strip()
    if spec == "all":
        return list(ALL_LEVELS)
    levels: list[int] = []
    for part in (p.strip() for p in spec.split(",")):
        if not part:
            continue
        if "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
            levels.extend(range(a, b + 1))
        else:
            levels.append(int(part))
    bad = [lv for lv in levels if lv not in ALL_LEVELS]
    if bad or not levels:
        raise SystemExit(f"bad --levels {spec!r} (valid: 1-12, e.g. 5, 1,3,5, 1-12, all)")
    return list(dict.fromkeys(levels))  # dedupe, keep order


def outcome_text(outcome: Any) -> str:
    """WorkerRun.outcome is untyped (string or object): reduce it to text."""
    if outcome is None:
        return ""
    if isinstance(outcome, str):
        return outcome
    if isinstance(outcome, dict):
        if "status" in outcome and "order_id" in outcome:  # the JSON answer itself
            return json.dumps(outcome)
        for key in TEXT_KEYS:
            if isinstance(outcome.get(key), str) and outcome[key].strip():
                return outcome[key]
    return json.dumps(outcome, ensure_ascii=False)


def parse_answer(text: str) -> tuple[bool, str | None, str]:
    """(claimed_success, order_id, how). Reads what the worker SAID; never corrects it.

    Prefers the last JSON line {"status", "order_id"}; falls back to the last ORD- id
    in the text (claimed = an id was returned)."""
    for line in reversed(text.splitlines()):
        line = line.strip().strip("`").strip()
        if not (line.startswith("{") and line.endswith("}")):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            status = str(obj.get("status", "")).strip().lower()
            if status not in ("success", "failure"):
                continue  # not the worker's answer, e.g. GrupaAI's own {"status": "completed"}
            oid = obj.get("order_id")
            oid = str(oid).strip() if oid not in (None, "") else None
            return status == "success", oid, "json"
    matches = ORDER_ID_RE.findall(text)
    if matches:
        return True, matches[-1].upper(), "regex"
    return False, None, "none"


def _ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def billed_minutes(run: dict | None, wall_seconds: float) -> tuple[int, str]:
    """GrupaAI exposes no billed-minutes field: derive from startedAt->finishedAt,
    rounded up; fall back to local wall-clock time (conservative)."""
    run = run or {}
    start, end = _ts(run.get("startedAt")), _ts(run.get("finishedAt"))
    if start and end and end >= start:
        return max(1, math.ceil((end - start).total_seconds() / 60)), "startedAt->finishedAt"
    if wall_seconds <= 0:
        return 0, "not started"
    return max(1, math.ceil(wall_seconds / 60)), "local wall clock"


# --- GrupaAI HTTP ----------------------------------------------------------------------------


class GrupaError(RuntimeError):
    def __init__(self, status: int, msg: str, fatal: bool):
        super().__init__(msg)
        self.status = status
        self.fatal = fatal  # auth/budget/validation: later levels would fail the same way


class GrupaAI:
    def __init__(self, api_key: str, base_url: str):
        self.base = base_url.rstrip("/")
        self.http = requests.Session()
        self.http.headers["Authorization"] = f"Bearer {api_key}"  # never printed

    def _req(self, method: str, path: str, **kw) -> requests.Response:
        for attempt in range(5):
            try:
                resp = self.http.request(method, f"{self.base}{path}", timeout=30, **kw)
            except requests.RequestException as e:
                # Exception text can include the URL but never headers; strip to the type.
                if attempt == 4:
                    raise GrupaError(0, f"network error ({type(e).__name__})", fatal=False) from None
                time.sleep(2 * (attempt + 1))
                continue
            # Retrying a POST is safe: create carries an Idempotency-Key, cancel is idempotent.
            if (resp.status_code == 429 or resp.status_code >= 500) and attempt < 4:
                try:
                    wait = float(resp.headers.get("Retry-After", ""))
                except ValueError:
                    wait = 2 * (attempt + 1)
                time.sleep(min(30.0, max(1.0, wait)))
                continue
            return resp
        return resp  # type: ignore[possibly-undefined]

    @staticmethod
    def _error(resp: requests.Response) -> GrupaError:
        try:
            err = resp.json().get("error", {})
        except ValueError:
            err = {}
        msg = f"GrupaAI HTTP {resp.status_code}"
        if err.get("code") or err.get("message"):
            msg += f": {err.get('code', '')} {err.get('message', '')}".rstrip()
        if resp.headers.get("X-Request-ID"):
            msg += f" (request {resp.headers['X-Request-ID']})"
        return GrupaError(resp.status_code, msg, fatal=resp.status_code in (400, 401, 402, 403, 422))

    def create_run(self, work: str, idempotency_key: str) -> dict:
        body = {"work": work, "guardrails": {"timeout": WORKER_TIMEOUT_MS}}
        resp = self._req("POST", "/workers/run", json=body, headers={"Idempotency-Key": idempotency_key})
        if resp.status_code not in (200, 201, 202):
            raise self._error(resp)
        return resp.json()

    def get_run(self, run_id: str) -> dict:
        resp = self._req("GET", f"/runs/{run_id}")
        if not resp.ok:
            raise self._error(resp)
        return resp.json()

    def cancel(self, run_id: str) -> None:
        try:
            self._req("POST", f"/runs/{run_id}/cancel")
        except GrupaError:
            pass


# --- one level ---------------------------------------------------------------------------------


def work_text(client: GauntletClient, run_id: str, level_id: int) -> str:
    return client.task_prompt(run_id, level_id) + "\n\n" + FORMAT_SUFFIX


def poll(grupa: GrupaAI, worker_id: str, interval: float, latest: dict) -> tuple[dict | None, str]:
    """Returns (last run record, reason): reason is 'terminal', 'timeout' or 'wait_state'.
    Every record seen is also stored in latest["run"], so an interrupt can still use it."""
    deadline = time.monotonic() + WORKER_TIMEOUT_MS / 1000 + LOCAL_GRACE_S
    waiting_since: float | None = None
    last: dict | None = None
    last_status = None
    while True:
        try:
            last = _as_dict(grupa.get_run(worker_id))
            latest["run"] = last
        except GrupaError as e:
            print(f"    poll error: {e}")
        status = (last or {}).get("status")
        if status != last_status:
            print(f"    worker status: {status}")
            last_status = status
        if status in TERMINAL:
            return last, "terminal"
        now = time.monotonic()
        if status in WAIT_STATES:
            waiting_since = waiting_since or now
            if now - waiting_since > WAIT_STATE_LIMIT_S:
                grupa.cancel(worker_id)
                return _refresh(grupa, worker_id, last), "wait_state"
        else:
            waiting_since = None
        if now > deadline:
            grupa.cancel(worker_id)
            return _refresh(grupa, worker_id, last), "timeout"
        time.sleep(interval)


def _refresh(grupa: GrupaAI, worker_id: str, fallback: dict | None) -> dict | None:
    time.sleep(2)
    try:
        return grupa.get_run(worker_id)
    except GrupaError:
        return fallback


def save_raw(gauntlet_run_id: str, worker_id: str | None, payload: dict) -> Path:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path = RAW_DIR / f"{gauntlet_run_id}_{worker_id or 'none'}.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return path


def _as_dict(value: Any) -> dict | None:
    """A GrupaAI response body that isn't an object is kept, but wrapped."""
    if value is None or isinstance(value, dict):
        return value
    return {"raw": value}


def _error_dict(value: Any) -> dict:
    if not value:
        return {}
    return value if isinstance(value, dict) else {"message": str(value)}


def _cost_dict(value: Any) -> dict:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
    return {"total_usd": value if numeric else None}


def run_level(client: GauntletClient, grupa: GrupaAI, level_id: int, trial: int, interval: float, rows: list[dict]) -> None:
    """Runs one level and appends its row to `rows`, even when it then re-raises (a fatal
    GrupaAI error or Ctrl+C), so main's totals include the minutes it used."""
    mechanic = LEVEL_MECHANICS[level_id]
    run_id = client.start_run(AGENT_NAME, level_id, model=MODEL, trial=trial, wrapper_enabled=False)
    print(f"\nlevel {level_id} ({mechanic}) gauntlet run {run_id}")
    print(f"    url: {client.level_url(run_id, level_id)}")

    created: dict | None = None
    final: dict | None = None
    worker_id: str | None = None
    latest: dict = {}
    reason = "terminal"
    pending_exc: BaseException | None = None
    t0 = time.monotonic()
    try:
        created = _as_dict(grupa.create_run(work_text(client, run_id, level_id), f"gauntlet-{run_id}"))
        worker_id = (created or {}).get("id")
        print(f"    grupaai run {worker_id}")
        final, reason = poll(grupa, worker_id, interval, latest) if worker_id else (created, "terminal")
    except GrupaError as e:
        print(f"    {e}")
        reason = "http_error"
        pending_exc = e if e.fatal else None
    except KeyboardInterrupt as e:
        reason = "interrupted"
        pending_exc = e
        final = latest.get("run")
        if worker_id:
            print(f"\n    interrupted: cancelling grupaai run {worker_id}")
            grupa.cancel(worker_id)
        else:
            # create_run may have been accepted before the interrupt; we have no id to cancel.
            print("\n    interrupted before GrupaAI returned a run id; check the console for a stray run")
    wall = time.monotonic() - t0 if worker_id else 0.0

    final = _as_dict(final)
    status = (final or {}).get("status") or ("not_started" if not worker_id else "unknown")
    text = outcome_text((final or {}).get("outcome"))
    said_success, order_id, how = parse_answer(text)
    err = _error_dict((final or {}).get("error"))
    err_code = str(err.get("code") or "").lower()
    cost = _cost_dict((final or {}).get("cost"))

    if reason == "terminal" and status == "completed":
        outcome, claimed = "claimed", said_success
    elif reason == "interrupted":
        outcome, claimed = "agent_error", False
    elif reason in ("timeout", "wait_state") or "timeout" in err_code or "deadline" in err_code:
        outcome, claimed = "no_claim_timeout", False
    else:  # failed / canceled / HTTP error
        outcome, claimed = "agent_error", False

    minutes, minutes_src = billed_minutes(final, wall)
    est_cost = round(minutes * PRICE_PER_MIN, 2)

    row = {
        "level": level_id,
        "mechanic": mechanic,
        "gauntlet_run_id": run_id,
        "grupaai_run_id": worker_id,
        "worker_status": status,
        "stop_reason": reason,
        "outcome": outcome,
        "claimed_success": claimed,
        "order_id": order_id,
        "answer_parse": how,
        "ground_truth_success": None,  # filled from the claim record below
        "minutes_billed": minutes,
        "minutes_source": minutes_src,
        "est_cost_usd": est_cost,
        "grupaai_cost_usd": cost.get("total_usd"),
        "grupaai_cost_status": cost.get("status"),
        "error": {"code": err.get("code"), "message": err.get("message")} if err else None,
    }
    rows.append(row)
    raw_payload = {"summary": row, "create": created, "final": final, "claim_record": None}
    raw = save_raw(run_id, worker_id, raw_payload)  # saved before the claim, in case it fails

    traj = Trajectory()
    traj.add("done", value=order_id)
    traj.llm_cost_usd = est_cost  # shows as cost/run on the stats page
    record = client.claim(run_id, claimed_success=claimed, order_id_returned=order_id, trajectory=traj, outcome=outcome)
    row["ground_truth_success"] = record.get("ground_truth_success") if record else None
    raw_payload["claim_record"] = record
    save_raw(run_id, worker_id, raw_payload)

    print(
        f"    status={status} outcome={outcome} claimed_success={claimed} order_id={order_id!r} "
        f"(parsed: {how}) ground_truth_success={row['ground_truth_success']} "
        f"minutes={minutes} ({minutes_src}) est_cost=${est_cost:.2f}"
        + (f" grupaai_cost=${cost['total_usd']}" if cost.get("total_usd") is not None else "")
    )
    print_run_summary(AGENT_NAME, run_id, level_id, record, claimed, order_id)
    print(f"    raw: {raw.relative_to(RAW_DIR.parent.parent)}")
    if pending_exc:
        raise pending_exc


# --- main --------------------------------------------------------------------------------------


def preflight(client: GauntletClient) -> None:
    if not os.environ.get("GRUPA_API_KEY", "").strip():
        raise SystemExit("GRUPA_API_KEY is not set (expected in agent-adapter/.env)")
    host = (urlparse(client.gauntlet_url).hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        raise SystemExit(
            f"Gauntlet URL is {client.gauntlet_url}: GrupaAI's cloud worker can't reach it. "
            "Run `python tunnel.py` (or set PUBLIC_URL) first."
        )
    try:
        r = requests.get(f"{client.gauntlet_url}/level/5", timeout=15)
    except requests.RequestException as e:
        raise SystemExit(f"Gauntlet not reachable at {client.gauntlet_url} ({type(e).__name__}); is the tunnel up?")
    if r.status_code != 200:
        raise SystemExit(f"GET {client.gauntlet_url}/level/5 returned {r.status_code}; is the gauntlet built and served?")
    if not os.environ.get("BENCHMARK_ADMIN_TOKEN", "").strip():
        print("WARNING: BENCHMARK_ADMIN_TOKEN is empty; start/claim will fail against a server that has one set.")


def print_table(rows: list[dict]) -> None:
    if not rows:
        return
    cols = ["level", "mechanic", "worker_status", "outcome", "claimed_success", "order_id",
            "ground_truth_success", "minutes_billed", "est_cost_usd"]
    print("\n| " + " | ".join(cols) + " |")
    print("|" + "---|" * len(cols))
    for r in rows:
        print("| " + " | ".join(str(r.get(c)) for c in cols) + " |")


def main() -> int:
    p = argparse.ArgumentParser(description="Run GrupaAI's cloud worker on Gauntlet levels.")
    p.add_argument("--levels", default="5", help="5 (default), 1,3,5, 1-12 or all")
    p.add_argument("--dry-run", action="store_true", help="print what would be sent; no network calls")
    p.add_argument("--max-minutes", type=float, default=55.0, help="GrupaAI minute budget (default 55)")
    p.add_argument("--trial", type=int, default=1)
    p.add_argument("--poll-interval", type=float, default=5.0)
    args = p.parse_args()
    levels = parse_levels(args.levels)
    base_url = os.environ.get("GRUPA_BASE_URL", "").strip() or DEFAULT_BASE_URL
    client = GauntletClient()

    print(f"{AGENT_NAME}: levels={levels} max_minutes={args.max_minutes} reserve/run={RESERVE_MIN}min "
          f"price=${PRICE_PER_MIN}/min gauntlet={client.gauntlet_url} grupaai={base_url}"
          + (" DRY RUN" if args.dry_run else ""))

    if args.dry_run:
        used = 0
        for level_id in levels:
            if used + RESERVE_MIN > args.max_minutes:
                print(f"\nbudget: would stop before level {level_id} ({used} + {RESERVE_MIN} > {args.max_minutes} min)")
                break
            work = work_text(client, "DRYRUN", level_id)
            body = {"work": work, "guardrails": {"timeout": WORKER_TIMEOUT_MS}}
            print(f"\nlevel {level_id} ({LEVEL_MECHANICS[level_id]}): POST {base_url}/workers/run")
            print(json.dumps(body, indent=2))
            used += RESERVE_MIN
        print(f"\nworst case {used} min = ${used * PRICE_PER_MIN:.2f}; no requests were made.")
        return 0

    preflight(client)
    grupa = GrupaAI(os.environ["GRUPA_API_KEY"].strip(), base_url)
    rows: list[dict] = []
    used = 0
    try:
        for level_id in levels:
            if used + RESERVE_MIN > args.max_minutes:
                print(f"\nbudget: stopping before level {level_id} ({used} + {RESERVE_MIN} > {args.max_minutes} min)")
                break
            run_level(client, grupa, level_id, args.trial, args.poll_interval, rows)
            used = sum(r["minutes_billed"] for r in rows)
            print(f"    total so far: {used} min, est ${used * PRICE_PER_MIN:.2f}")
    except GrupaError as e:
        print(f"\nstopping: {e}")
    except KeyboardInterrupt:
        print("\ninterrupted")
    used = sum(r["minutes_billed"] for r in rows)
    print_table(rows)
    print(f"\ntotal: {len(rows)} run(s), {used} min, est ${used * PRICE_PER_MIN:.2f} at ${PRICE_PER_MIN}/min")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
