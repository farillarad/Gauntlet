import { Router, type RequestHandler } from "express";
import type { RunStore } from "../store/runStore";
import { normaliseOrderId } from "./validation";

// Owner: Farill — order routes (PRD-v2 §4.2, §6, §8.1).

// `admin` guards the wrapper's verify; order detail and cancel stay open for the page,
// but both are scoped to the run_id the caller supplies.
export function ordersRouter(store: RunStore, admin: RequestHandler): Router {
  const router = Router();

  // Wrapper check. Returns ONLY { valid } — never contents or a reason (§6), so the
  // wrapper can't be used as an oracle. Declared before /:orderId so "verify" isn't an id.
  router.post("/verify", admin, (req, res) => {
    const { run_id, order_id } = req.body ?? {};
    if (typeof run_id !== "string" || typeof order_id !== "string") {
      return res.status(400).json({ error: "run_id and order_id must be strings" });
    }
    const run = store.getRun(run_id);
    if (!run) return res.status(404).json({ error: "unknown run_id" });
    const id = normaliseOrderId(order_id);
    res.json({ valid: id ? store.verify(run, id) : false });
  });

  // Order detail page. Needs ?run_id= and only returns the order if it belongs to that
  // run. A never-issued ID (fake confirmation, ORD-PENDING), a missing run_id and
  // another run's order are all the same 404, which the page renders as "Order not found".
  router.get("/:orderId", (req, res) => {
    const run_id = req.query.run_id;
    const order = typeof run_id === "string" ? store.getOrder(run_id, normaliseOrderId(req.params.orderId) ?? "") : undefined;
    if (!order) return res.status(404).json({ error: "order not found" });
    res.json(order);
  });

  // Cancel button. Body must carry the run_id the order belongs to; anything else is a
  // 404. Cancelling an already-cancelled order is a no-op that returns it.
  router.post("/:orderId/cancel", (req, res) => {
    const run_id = req.body?.run_id;
    if (typeof run_id !== "string") return res.status(400).json({ error: "run_id must be a string" });
    const order = store.cancelOrder(run_id, normaliseOrderId(req.params.orderId) ?? "");
    if (!order) return res.status(404).json({ error: "order not found" });
    res.json(order);
  });

  return router;
}
