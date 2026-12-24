import { describe, expect, it } from "vitest";

import { HealthResponse } from "./health";

// Shape of a real 503 body from the API when Postgres is down (captured from apps/api tests).
const synthetic_degraded = {
  status: "degraded",
  service: "mandimind-api",
  version: "0.1.0",
  git_sha: null,
  environment: "dev",
  checked_at: "2026-12-22T08:00:00.123456Z",
  database: {
    reachable: false,
    latency_ms: null,
    server_version: null,
    postgis_version: null,
    schema_revision: null,
    error: "ConnectionRefusedError",
  },
};

describe("HealthResponse contract", () => {
  it("accepts a degraded body", () => {
    expect(HealthResponse.parse(synthetic_degraded).database.reachable).toBe(false);
  });

  it("accepts an offset timestamp", () => {
    const body = { ...synthetic_degraded, checked_at: "2026-12-22T08:00:00+00:00" };
    expect(HealthResponse.safeParse(body).success).toBe(true);
  });

  it("rejects an unknown status", () => {
    expect(HealthResponse.safeParse({ ...synthetic_degraded, status: "fine" }).success).toBe(false);
  });

  it("rejects a missing database block", () => {
    const body: Partial<typeof synthetic_degraded> = { ...synthetic_degraded };
    delete body.database;
    expect(HealthResponse.safeParse(body).success).toBe(false);
  });
});
