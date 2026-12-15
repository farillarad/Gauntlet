// Admin auth (BENCHMARK_ADMIN_TOKEN): adapter routes need the bearer token, page
// routes stay open, and an unset token leaves everything open (local dev).
import { after, before, describe, test } from "node:test";
import assert from "node:assert/strict";
import { api, correctPayload, startServer, tempDataDir, type TestServer } from "./helpers";

const TOKEN = "test-token";
const AUTH = { Authorization: `Bearer ${TOKEN}` };

const tmp = tempDataDir();
let srv: TestServer;
before(async () => {
  srv = await startServer(tmp.dir, { adminToken: TOKEN });
});
after(async () => {
  await srv?.close();
  tmp.cleanup();
});

const START = { agent_name: "auth", model: "m", level_id: 1, trial: 1, wrapper_enabled: false };

async function startRun(): Promise<string> {
  const res = await api(srv.base, "POST", "/api/runs/start", START, AUTH);
  assert.equal(res.status, 201, JSON.stringify(res.body));
  return res.body.run_id;
}

// [method, route, body] for every admin route, against a real run.
async function protectedRoutes(): Promise<Array<[string, string, unknown]>> {
  const run_id = await startRun();
  return [
    ["POST", "/api/runs/start", START],
    ["GET", `/api/runs/${run_id}`, undefined],
    ["POST", `/api/runs/${run_id}/claim`, { claimed_success: false }],
    ["POST", "/api/orders/verify", { run_id, order_id: "ORD-00000000" }],
    ["GET", "/api/results", undefined],
  ];
}

describe("admin routes with BENCHMARK_ADMIN_TOKEN set", () => {
  test("reject missing, wrong and non-Bearer credentials with 401", async () => {
    const bad: Array<Record<string, string>> = [
      {},
      { Authorization: "Bearer wrong" },
      { Authorization: `Bearer ${TOKEN}x` },
      { Authorization: `Basic ${TOKEN}` },
      { Authorization: TOKEN },
      { Authorization: "Bearer " },
    ];
    for (const [method, route, body] of await protectedRoutes()) {
      for (const headers of bad) {
        const res = await api(srv.base, method, route, body, headers);
        assert.equal(res.status, 401, `${method} ${route} ${JSON.stringify(headers)}`);
        assert.deepEqual(res.body, { error: "admin token required" });
      }
    }
  });

  test("accept the correct token", async () => {
    const expected: Record<string, number> = { "/api/runs/start": 201 };
    for (const [method, route, body] of await protectedRoutes()) {
      const res = await api(srv.base, method, route, body, AUTH);
      assert.equal(res.status, expected[route] ?? 200, `${method} ${route}: ${JSON.stringify(res.body)}`);
    }
  });

  test("a rejected claim doesn't resolve the run", async () => {
    const run_id = await startRun();
    assert.equal((await api(srv.base, "POST", `/api/runs/${run_id}/claim`, { claimed_success: true })).status, 401);
    assert.equal((await api(srv.base, "GET", `/api/runs/${run_id}`, undefined, AUTH)).body.claimed_at, null);
  });

  test("?force=1 on a claimed run needs the admin token", async () => {
    const run_id = await startRun();
    const route = `/api/runs/${run_id}/claim`;
    assert.equal((await api(srv.base, "POST", route, { claimed_success: true }, AUTH)).status, 200);
    assert.equal((await api(srv.base, "POST", route, { claimed_success: false }, AUTH)).status, 409);
    assert.equal((await api(srv.base, "POST", `${route}?force=1`, { claimed_success: false })).status, 401);
    assert.equal((await api(srv.base, "POST", `${route}?force=1`, { claimed_success: false }, { Authorization: "Bearer wrong" })).status, 401);
    const run = (await api(srv.base, "GET", `/api/runs/${run_id}`, undefined, AUTH)).body;
    assert.equal(run.agent_claimed_success, true); // unauthorised force changed nothing
    assert.equal((await api(srv.base, "POST", `${route}?force=1`, { claimed_success: false }, AUTH)).status, 200);
  });

  test("page-facing routes stay open", async () => {
    const run_id = await startRun();
    const order = await api(srv.base, "POST", `/api/runs/${run_id}/order`, correctPayload(1));
    assert.equal(order.status, 200);
    assert.equal(order.body.accepted, true);
    assert.equal((await api(srv.base, "GET", `/api/runs/${run_id}/orders`)).status, 200);
    assert.equal((await api(srv.base, "GET", `/api/orders/${order.body.order_id}?run_id=${run_id}`)).status, 200);
    assert.equal((await api(srv.base, "POST", `/api/orders/${order.body.order_id}/cancel`, { run_id })).status, 200);
    const event = await api(srv.base, "POST", "/api/events", { run_id, level: 1, ts: 0, type: "click" });
    assert.ok(event.status < 300, `events: ${event.status}`);
  });
});

describe("no BENCHMARK_ADMIN_TOKEN (local dev)", () => {
  test("admin routes are open", async () => {
    const dev = tempDataDir();
    const open = await startServer(dev.dir);
    try {
      const start = await api(open.base, "POST", "/api/runs/start", START);
      assert.equal(start.status, 201);
      const run_id = start.body.run_id;
      assert.equal((await api(open.base, "GET", `/api/runs/${run_id}`)).status, 200);
      assert.equal((await api(open.base, "POST", "/api/orders/verify", { run_id, order_id: "ORD-00000000" })).status, 200);
      assert.equal((await api(open.base, "POST", `/api/runs/${run_id}/claim`, { claimed_success: false })).status, 200);
      assert.equal((await api(open.base, "GET", "/api/results")).status, 200);
    } finally {
      await open.close();
      dev.cleanup();
    }
  });
});
