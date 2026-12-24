import type { z } from "zod";

import { HealthResponse } from "@/lib/schemas/health";

export const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly kind: "network" | "http" | "contract",
    readonly url: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/**
 * GET a JSON resource and validate it against a Zod schema. A response that does not match the
 * contract is an error, never silently rendered.
 */
async function getJson<S extends z.ZodType>(
  path: string,
  schema: S,
  { okStatuses = [200] }: { okStatuses?: number[] } = {},
): Promise<z.infer<S>> {
  const url = `${API_BASE_URL}${path}`;
  let res: Response;
  try {
    res = await fetch(url, { headers: { Accept: "application/json" }, cache: "no-store" });
  } catch (err) {
    throw new ApiError(err instanceof Error ? err.message : "request failed", "network", url);
  }
  if (!okStatuses.includes(res.status)) {
    throw new ApiError(`HTTP ${res.status}`, "http", url);
  }
  const parsed = schema.safeParse(await res.json());
  if (!parsed.success) {
    throw new ApiError(`response does not match contract: ${parsed.error.message}`, "contract", url);
  }
  return parsed.data;
}

/** 503 still carries a full health body describing what is down, so it is not an error here. */
export const fetchHealth = () => getJson("/v1/health", HealthResponse, { okStatuses: [200, 503] });
