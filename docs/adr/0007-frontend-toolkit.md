# 0007. Frontend toolkit

- Status: accepted
- Date: 2026-12-22

## Decision

- **Next.js 16 (App Router) + TypeScript strict.** We keep the generated defaults
  `cacheComponents` and `partialPrefetching`, and use `output: "standalone"` for a small Docker
  image.
- **Tailwind CSS 4 with only our tokens.** `globals.css` resets `--color-*`, `--font-*`,
  `--radius-*` and `--shadow-*` to `initial`, so Tailwind's default palette cannot leak in.
  Utilities are semantic (`bg-canvas`, `text-muted`, `text-up`) and resolve to per-theme CSS
  variables.
- **Radix primitives** when we need accessible behaviour (dialogs, popovers, the command
  palette). **No shadcn/ui**: its default look is exactly what BUILD_PROMPT §0.2 rules out.
- **TanStack Query** for fetching and **Zod** to validate every API response. A response that
  breaks the contract is an error state, never rendered.
- **visx / D3** for bespoke charts, **MapLibre GL + deck.gl** for maps, and **motion** for
  purposeful animation. These are added in M7 when the pages that use them are built.
- **Lucide** icons at a 1.5px stroke, set globally in CSS.
- **Fonts** come from `next/font/google`: Fraunces, IBM Plex Sans and IBM Plex Mono, self-hosted
  at build time with no runtime Google requests.
- **Testing:**
  - Vitest for units: token contrast and the Zod ↔ OpenAPI contract.
  - Playwright for screenshots in light/dark × desktop/mobile, with axe accessibility checks on
    every page.

## Consequences

- The Zod schemas are hand-written, and a contract test compares them with the generated
  `openapi.json`. CI fails if the API changes without the web app following.
