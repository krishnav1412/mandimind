"use client";

import { useQuery } from "@tanstack/react-query";
import { RotateCw, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";

import { ApiError, fetchHealth } from "@/lib/api";
import type { HealthResponse } from "@/lib/schemas/health";

const IST = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

export function HealthPanel() {
  const query = useQuery({ queryKey: ["health"], queryFn: fetchHealth, refetchInterval: 30_000 });

  if (query.isPending) return <HealthSkeleton />;
  if (query.isError) return <HealthError error={query.error} onRetry={() => void query.refetch()} retrying={query.isFetching} />;
  return <HealthReport data={query.data} />;
}

function HealthReport({ data }: { data: HealthResponse }) {
  const ok = data.status === "ok";
  const db = data.database;
  return (
    <div className="space-y-6" aria-live="polite">
      <p className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className={`inline-flex items-center gap-2 font-medium ${ok ? "text-up" : "text-down"}`}>
          <span aria-hidden className={`size-2 rounded-full ${ok ? "bg-up" : "bg-down"}`} />
          {ok ? "All services reachable" : "Degraded"}
        </span>
        {ok ? null : <span className="text-sm text-fg">{degradedReason(data)}</span>}
        <span className="font-mono text-sm text-muted">
          checked {IST.format(new Date(data.checked_at))} IST
        </span>
      </p>

      <div className="grid gap-4 md:grid-cols-2">
        <Panel title="API">
          <Row label="Service">{data.service}</Row>
          <Row label="Version">{data.version}</Row>
          <Row label="Commit">{data.git_sha ? data.git_sha.slice(0, 12) : <Missing>not recorded</Missing>}</Row>
          <Row label="Environment">{data.environment}</Row>
        </Panel>
        <Panel title="Database">
          <Row label="Reachable">
            <span className={db.reachable ? "text-up" : "text-down"}>{db.reachable ? "yes" : "no"}</span>
          </Row>
          <Row label="PostgreSQL">{db.server_version ?? <Missing>unknown</Missing>}</Row>
          <Row label="PostGIS">
            {db.postgis_version ?? <Missing>{db.reachable ? "not installed" : "unknown"}</Missing>}
          </Row>
          <Row label="Schema revision">
            {db.schema_revision ?? <Missing>{db.reachable ? "no migrations applied" : "unknown"}</Missing>}
          </Row>
          <Row label="Probe latency">
            {db.latency_ms === null ? <Missing>n/a</Missing> : `${db.latency_ms.toFixed(1)} ms`}
          </Row>
          {db.error ? (
            <Row label="Error">
              <span className="text-down">{db.error}</span>
            </Row>
          ) : null}
        </Panel>
      </div>
    </div>
  );
}

function degradedReason({ database: db }: HealthResponse): string {
  if (!db.reachable) return `The database did not answer${db.error ? ` (${db.error})` : ""}.`;
  if (!db.postgis_version) return "PostGIS is missing; run make migrate.";
  return "A dependency is unavailable.";
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="rounded-md border border-rule bg-surface" aria-label={title}>
      <h2 className="border-b border-rule px-5 py-3 text-xs font-medium uppercase tracking-[0.08em] text-muted">
        {title}
      </h2>
      <dl className="divide-y divide-rule px-5">{children}</dl>
    </section>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-2.5">
      <dt className="text-sm text-muted">{label}</dt>
      <dd className="text-right font-mono text-sm text-fg">{children}</dd>
    </div>
  );
}

function Missing({ children }: { children: ReactNode }) {
  return <span className="text-muted">{children}</span>;
}

function HealthError({ error, onRetry, retrying }: { error: Error; onRetry: () => void; retrying: boolean }) {
  const url = error instanceof ApiError ? error.url : undefined;
  return (
    <div role="alert" className="rounded-md border border-rule border-l-2 border-l-down bg-surface px-5 py-4">
      <p className="flex items-center gap-2 font-medium text-fg">
        <TriangleAlert aria-hidden size={18} className="text-down" />
        The API did not answer
      </p>
      <p className="mt-2 text-sm text-muted">
        {url ? (
          <>
            Tried <code className="font-mono text-fg">{url}</code>.{" "}
          </>
        ) : null}
        {error.message}. Start the stack with <code className="font-mono text-fg">make dev</code> and retry.
      </p>
      <button
        type="button"
        onClick={onRetry}
        disabled={retrying}
        className="mt-4 inline-flex items-center gap-2 rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-on-primary transition-opacity duration-150 disabled:opacity-60"
      >
        <RotateCw aria-hidden size={14} className={retrying ? "animate-spin" : undefined} />
        Retry
      </button>
    </div>
  );
}

function HealthSkeleton() {
  return (
    <div className="space-y-6" aria-busy="true" aria-label="Loading service status">
      <div className="h-6 w-64 animate-pulse rounded-sm bg-surface" />
      <div className="grid gap-4 md:grid-cols-2">
        {[4, 5].map((rows) => (
          <div key={rows} className="rounded-md border border-rule bg-surface">
            <div className="border-b border-rule px-5 py-3">
              <div className="h-3 w-20 animate-pulse rounded-sm bg-rule" />
            </div>
            <div className="divide-y divide-rule px-5">
              {Array.from({ length: rows }, (_, i) => (
                <div key={i} className="flex justify-between py-3">
                  <div className="h-3 w-24 animate-pulse rounded-sm bg-rule" />
                  <div className="h-3 w-16 animate-pulse rounded-sm bg-rule" />
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
