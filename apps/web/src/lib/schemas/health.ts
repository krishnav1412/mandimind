import { z } from "zod";

/** Mirrors `HealthResponse` in apps/api/src/mandimind/api/routes/health.py. */
export const DatabaseHealth = z.object({
  reachable: z.boolean(),
  latency_ms: z.number().nonnegative().nullable(),
  server_version: z.string().nullable(),
  postgis_version: z.string().nullable(),
  schema_revision: z.string().nullable(),
  error: z.string().nullable(),
});

export const HealthResponse = z.object({
  status: z.enum(["ok", "degraded"]),
  service: z.literal("mandimind-api"),
  version: z.string(),
  git_sha: z.string().nullable(),
  environment: z.enum(["dev", "test", "prod"]),
  checked_at: z.iso.datetime({ offset: true }),
  database: DatabaseHealth,
});

export type HealthResponse = z.infer<typeof HealthResponse>;
