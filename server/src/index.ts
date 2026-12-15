import dotenv from "dotenv";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createGauntletServer } from "./app";
import { RunStore } from "./store/runStore";

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, "../..");
// server/.env, whatever the working directory (here = server/src or server/dist).
// Variables already set in the shell win.
dotenv.config({ path: path.join(here, "../.env") });

const store = new RunStore(process.env.DATA_DIR ?? path.join(repoRoot, "data"));
const server = createGauntletServer({
  store,
  gauntletDist: process.env.GAUNTLET_DIST ?? path.join(repoRoot, "apps/gauntlet/dist"),
  adminToken: process.env.BENCHMARK_ADMIN_TOKEN?.trim() || undefined,
});

const PORT = Number(process.env.PORT ?? 4000);
server.listen(PORT, () => {
  console.log(`gauntlet server on :${PORT} (${store.listRuns().length} runs loaded from disk)`);
});
