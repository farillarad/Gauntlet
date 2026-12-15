import { createHash, timingSafeEqual } from "node:crypto";
import type { RequestHandler } from "express";

// Admin auth for the adapter-facing routes (start, claim, verify, run detail, results).
// Page-facing routes stay open: the gauntlet runs in an agent's browser with no token.
// No token configured = local dev: everything is allowed (warnIfOpen says so loudly).

const digest = (s: string) => createHash("sha256").update(s).digest();

export function requireAdmin(token: string | undefined): RequestHandler {
  if (!token) return (_req, _res, next) => next();
  const expected = digest(token);
  return (req, res, next) => {
    const match = /^Bearer\s+(.+)$/i.exec(req.get("authorization") ?? "");
    // Compare fixed-length digests so neither content nor length leaks through timing.
    if (match && timingSafeEqual(digest(match[1].trim()), expected)) return next();
    res.set("WWW-Authenticate", "Bearer").status(401).json({ error: "admin token required" });
  };
}

export function warnIfOpen(token: string | undefined): void {
  if (token) return;
  console.warn(
    [
      "",
      "!!! BENCHMARK_ADMIN_TOKEN is not set: admin routes (start, claim, verify, run detail,",
      "!!! results) are OPEN to anyone who can reach this server. Fine for local dev only.",
      "!!! Set BENCHMARK_ADMIN_TOKEN before exposing the server publicly.",
      "",
    ].join("\n"),
  );
}
