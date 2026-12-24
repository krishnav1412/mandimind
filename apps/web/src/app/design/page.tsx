import type { Metadata } from "next";
import { ArrowDownRight, ArrowUpRight, Map, Satellite, Scale, Sprout, Warehouse } from "lucide-react";

import { contrastRatio } from "@/design/color";
import {
  contrastRequirements,
  derived,
  palette,
  spacing,
  themes,
  type SemanticRole,
  type ThemeName,
} from "@/design/tokens";

export const metadata: Metadata = { title: "Design system" };

const ROLE_LABEL: Record<SemanticRole, string> = {
  canvas: "Canvas",
  surface: "Surface",
  rule: "Rule",
  fg: "Text",
  muted: "Muted text",
  accent: "Accent",
  up: "Up",
  down: "Down",
  dataMuted: "Data, muted",
  dataSecondary: "Data, secondary",
  primary: "Primary",
  onPrimary: "On primary",
};

export default function DesignPage() {
  return (
    <div className="mx-auto max-w-[1280px] space-y-16 px-6 py-12">
      <header className="max-w-2xl">
        <h1 className="font-display text-4xl font-medium tracking-tight">Design system</h1>
        <p className="mt-3 text-muted">
          The agri-market terminal tokens, rendered from <code className="font-mono text-fg">src/design/tokens.ts</code>.
          Contrast figures below are computed from those values when this page is built.
        </p>
      </header>

      <Section title="Brand palette" note="From the build spec, unchanged.">
        <Swatches colors={palette} />
      </Section>

      <Section
        title="Derived shades"
        note="Same OKLCH hue and chroma as their parent, lightness moved until text passes 4.5:1 on that theme."
      >
        <Swatches colors={derived} />
      </Section>

      <Section title="Theme roles" note="Each theme rendered in place, whatever theme this page is in.">
        <div className="grid gap-4 md:grid-cols-2">
          {(["dark", "light"] as ThemeName[]).map((t) => (
            <ThemePreview key={t} theme={t} />
          ))}
        </div>
      </Section>

      <Section title="Contrast checks" note="WCAG 2.x ratios. Text needs 4.5:1; chart marks need 3:1.">
        <ContrastTable />
      </Section>

      <Section title="Type">
        <div className="space-y-6">
          <TypeSample label="Display · Fraunces" className="font-display text-5xl font-medium tracking-tight">
            Pulse markets, read closely
          </TypeSample>
          <TypeSample label="Heading · IBM Plex Sans 600" className="text-2xl font-semibold">
            Arrivals, prices and policy in one view
          </TypeSample>
          <TypeSample label="Body · IBM Plex Sans 400" className="max-w-2xl text-base">
            Body copy is set in Plex Sans at 16px with a 1.5 line height. Devanagari is added with IBM Plex Sans Devanagari when the Hindi strings land.
          </TypeSample>
          <TypeSample label="Figures · IBM Plex Mono, tabular" className="font-mono text-2xl">
            <span className="block">0123456789</span>
            <span className="block">1111111111</span>
          </TypeSample>
        </div>
      </Section>

      <Section title="Direction" note="Colour is never the only signal: every change carries a sign and an arrow.">
        <div className="flex flex-wrap gap-8 text-lg">
          <span className="inline-flex items-center gap-1.5 text-up">
            <ArrowUpRight aria-hidden size={20} /> rising
          </span>
          <span className="inline-flex items-center gap-1.5 text-down">
            <ArrowDownRight aria-hidden size={20} /> falling
          </span>
        </div>
      </Section>

      <Section title="Icons" note="Lucide at a 1.5px stroke. No emoji anywhere in the interface.">
        <div className="flex flex-wrap gap-6 text-muted">
          {[
            { Icon: Map, name: "map" },
            { Icon: Satellite, name: "satellite" },
            { Icon: Sprout, name: "sprout" },
            { Icon: Warehouse, name: "warehouse" },
            { Icon: Scale, name: "scale" },
          ].map(({ Icon, name }) => (
            <figure key={name} className="flex w-20 flex-col items-center gap-2">
              <Icon aria-hidden size={28} className="text-fg" />
              <figcaption className="font-mono text-xs">{name}</figcaption>
            </figure>
          ))}
        </div>
      </Section>

      <Section title="Spacing" note="4px base scale, drawn at actual size.">
        <div className="space-y-2">
          {spacing.slice(1).map((px) => (
            <div key={px} className="flex items-center gap-4">
              <span className="w-12 text-right font-mono text-xs text-muted">{px}</span>
              <span className="h-3 rounded-sm bg-data-secondary" style={{ width: px }} />
            </div>
          ))}
        </div>
      </Section>
    </div>
  );
}

function Section({ title, note, children }: { title: string; note?: string; children: React.ReactNode }) {
  return (
    <section aria-labelledby={`s-${title}`} className="grid gap-6 border-t border-rule pt-6 lg:grid-cols-12">
      <div className="lg:col-span-3">
        <h2 id={`s-${title}`} className="text-sm font-semibold uppercase tracking-[0.08em]">
          {title}
        </h2>
        {note ? <p className="mt-2 text-sm text-muted">{note}</p> : null}
      </div>
      <div className="lg:col-span-9">{children}</div>
    </section>
  );
}

function Swatches({ colors }: { colors: Record<string, string> }) {
  return (
    <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
      {Object.entries(colors).map(([name, hex]) => (
        <li key={name} className="overflow-hidden rounded-md border border-rule">
          <div className="h-16" style={{ background: hex }} />
          <div className="bg-surface px-3 py-2">
            <div className="text-sm">{name}</div>
            <div className="font-mono text-xs text-muted">{hex}</div>
          </div>
        </li>
      ))}
    </ul>
  );
}

function ThemePreview({ theme }: { theme: ThemeName }) {
  const t = themes[theme];
  return (
    <div data-theme={theme} className="rounded-md border border-rule bg-canvas p-5 text-fg">
      <div className="mb-4 flex items-baseline justify-between">
        <span className="font-display text-xl">{theme === "dark" ? "Dark (default)" : "Light"}</span>
        <span className="text-sm text-muted">muted text</span>
      </div>
      <div className="rounded-md border border-rule bg-surface p-4">
        <ul className="grid gap-y-2">
          {(Object.keys(t) as SemanticRole[]).map((role) => (
            <li key={role} className="flex items-center gap-3 text-sm">
              <span aria-hidden className="size-4 rounded-sm border border-rule" style={{ background: t[role] }} />
              <span className="flex-1">{ROLE_LABEL[role]}</span>
              <span className="font-mono text-xs text-muted">{t[role]}</span>
            </li>
          ))}
        </ul>
        <div className="mt-4 flex items-center gap-4 text-sm">
          <span className="text-accent">accent</span>
          <span className="inline-flex items-center gap-1 text-up">
            <ArrowUpRight aria-hidden size={14} /> up
          </span>
          <span className="inline-flex items-center gap-1 text-down">
            <ArrowDownRight aria-hidden size={14} /> down
          </span>
          <span className="ml-auto rounded-md bg-primary px-3 py-1 font-medium text-on-primary">Primary</span>
        </div>
      </div>
    </div>
  );
}

function ContrastTable() {
  return (
    <div className="overflow-x-auto rounded-md border border-rule">
      <table className="w-full text-sm">
        <caption className="sr-only">Measured contrast ratio of each token pairing, per theme</caption>
        <thead className="bg-surface text-left text-xs uppercase tracking-[0.06em] text-muted">
          <tr>
            <th scope="col" className="px-4 py-2 font-medium">Pairing</th>
            <th scope="col" className="hidden px-4 py-2 font-medium sm:table-cell">Used for</th>
            <th scope="col" className="px-4 py-2 text-right font-medium">Needs</th>
            <th scope="col" className="px-4 py-2 text-right font-medium">Dark</th>
            <th scope="col" className="px-4 py-2 text-right font-medium">Light</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-rule">
          {contrastRequirements.map((r) => (
            <tr key={`${r.fg}-${r.bg}`}>
              <th scope="row" className="px-4 py-2 text-left font-normal">
                {ROLE_LABEL[r.fg]} on {ROLE_LABEL[r.bg].toLowerCase()}
              </th>
              <td className="hidden px-4 py-2 text-muted sm:table-cell">{r.use}</td>
              <td className="px-4 py-2 text-right font-mono">{r.min.toFixed(1)}</td>
              {(["dark", "light"] as ThemeName[]).map((t) => {
                const ratio = contrastRatio(themes[t][r.fg], themes[t][r.bg]);
                const pass = ratio >= r.min;
                return (
                  <td key={t} className={`px-4 py-2 text-right font-mono ${pass ? "" : "text-down"}`}>
                    {ratio.toFixed(2)}
                    <span className="sr-only">{pass ? " passes" : " fails"}</span>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function TypeSample({ label, className, children }: { label: string; className: string; children: React.ReactNode }) {
  return (
    <div>
      <div className="mb-1 font-mono text-xs text-muted">{label}</div>
      <div className={className}>{children}</div>
    </div>
  );
}
