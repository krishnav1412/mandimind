// Serve the production build the same way the Docker image does: the standalone server plus
// the static assets Next leaves for a CDN. Usage: node scripts/serve-standalone.mjs [port]
import { cpSync, existsSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const root = join(import.meta.dirname, "..");
const out = join(root, ".next", "standalone");
if (!existsSync(join(out, "server.js"))) {
  console.error("No standalone build found. Run `npm run build` first.");
  process.exit(1);
}
cpSync(join(root, ".next", "static"), join(out, ".next", "static"), { recursive: true });
if (existsSync(join(root, "public"))) cpSync(join(root, "public"), join(out, "public"), { recursive: true });

process.env.PORT = process.argv[2] ?? process.env.PORT ?? "3000";
process.env.HOSTNAME ??= "127.0.0.1";
await import(pathToFileURL(join(out, "server.js")).href);
