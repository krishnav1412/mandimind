import { HealthPanel } from "@/components/health-panel";

export default function StatusPage() {
  return (
    <div className="mx-auto max-w-[1280px] px-6 py-12">
      <header className="mb-10 max-w-2xl">
        <h1 className="font-display text-4xl font-medium tracking-tight">System status</h1>
        <p className="mt-3 text-muted">
          Live state of the services MandiMind runs on, read from <code className="font-mono text-fg">/v1/health</code>{" "}
          every 30 seconds. Market data, forecasts and policy events appear here only once their pipelines have
          produced them.
        </p>
      </header>
      <HealthPanel />
    </div>
  );
}
