# Module: `apps/web` (design system and M0 pages)

**Owner:** Hridham Saha (design system shared by all)

## What it does (M0)

- **`/` System status** shows the live `/v1/health` response, refetched every 30 s. It has
  three real states:
  - a loading skeleton shaped like the panels;
  - an error state saying which URL failed and how to start the stack;
  - a report, including a *Degraded* state that names the cause.
- **`/design`** is a design-system specimen: the brand palette, derived shades, both themes
  rendered side by side, and a contrast table computed from the tokens.
- Dark theme is the default. The light theme toggle persists in `localStorage` and is applied
  before first paint, so there is no flash.

## Design tokens

`src/design/tokens.ts` is the only source of colour values. Components use **semantic roles**
(`text-up`, `bg-surface`), never hex values. [ADR 0010](../adr/0010-accessible-theme-shades.md)
explains the derived shades.

### Key equations

WCAG relative luminance, with sRGB channels linearised as
$c_{lin} = c/12.92$ if $c \le 0.04045$, else $((c+0.055)/1.055)^{2.4}$:

$$L = 0.2126R + 0.7152G + 0.0722B$$

$$\text{contrast} = \frac{L_{\text{lighter}} + 0.05}{L_{\text{darker}} + 0.05}$$

Text needs at least 4.5:1 and chart marks at least 3:1. Derived shades move only OKLCH
lightness $L$ and keep chroma $C$ and hue $h$, so they read as the same colour family.

## Tests

- `tokens.test.ts` checks every required pairing in both themes, checks that `globals.css`
  matches `tokens.ts`, and checks that up and down stay apart under simulated protan, deutan and
  tritan vision.
- `contract.test.ts` checks the Zod schemas against the API's OpenAPI document.
- `e2e/pages.spec.ts` (Playwright) covers every page in dark and light on desktop and mobile. It
  takes a full-page screenshot, runs **axe** (WCAG 2.1 AA) and fails on any unexpected console
  error. It also tests the theme toggle and the skip link.

## Likely viva questions

**Why not use the spec's forest green directly for "up" in dark mode?**
Measured, it is 2.78:1 on the dark background. That is below the 3:1 WCAG minimum for graphics,
so up-ticks would be hard to see, especially for low-vision users. We lifted its OKLCH
lightness, keeping the same hue, until text passes 4.5:1.

**How does a colour-blind user tell up from down?**
Not by colour alone. Under simulated deuteranopia the two are only weakly separable
(ΔE ≈ 0.09), so every change carries a sign and an arrow glyph.

**Why validate API responses at runtime when TypeScript already has types?**
TypeScript types vanish at runtime. If the API changes shape, Zod turns that into an explicit
error state instead of a chart quietly showing `undefined`, which matters under the
no-fake-numbers rule.
