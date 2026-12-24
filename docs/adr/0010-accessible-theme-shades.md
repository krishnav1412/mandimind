# 0010. Accessible theme shades derived from the brand palette

- Status: accepted
- Date: 2026-12-22

## Context

The spec's palette is kept exactly. Measured WCAG 2.x contrast showed problems:

| Colour | on soil (dark bg) | on paper (light bg) |
|---|---|---|
| forest `#1F6B4F` (up) | **2.78** | 5.93 |
| masur `#B4532F` (down) | 3.58 | 4.60 |
| slate `#3B5566` | **2.27** | 7.25 |
| turmeric `#C8892B` | 6.00 | **2.75** |
| sage `#6E8F7A` | 4.98 | **3.31** |

Forest as the "up" colour on the default dark theme fails even the 3:1 minimum for graphics.

## Decision

- **The brand palette stays unchanged** and is used as-is wherever it passes.
- **Derived shades fill the gaps.** Each one keeps the parent's OKLCH hue and chroma and moves
  only lightness, until text reaches 4.5:1 on both its theme's canvas and surface:
  - Dark theme: `forestLift #4D9577`, `masurLift #D16D49`, `slateLift #708C9F`.
  - Light theme: `turmericDeep #A06300`, `sageDeep #577763`. Light panels are white
    (`#FFFFFF`) and rules are `#DAD7CE`.
- **Components use semantic roles** (`canvas, surface, rule, fg, muted, accent, up, down,
  dataMuted, dataSecondary, primary, onPrimary`), never raw palette names.
- **One source:** `apps/web/src/design/tokens.ts` holds the values. A Vitest suite checks every
  required pairing (text 4.5:1, chart marks 3:1) and checks that `globals.css` matches.
- **Colour-vision deficiency:** simulated with the Machado 2009 matrices, up and down remain
  distinguishable but only weakly: OKLab ΔE is about 0.04–0.09 under protan and deutan. So
  **colour is never the only signal.** Every change carries a sign and an arrow glyph.

## Consequences

- The `/design` page renders both themes and the measured ratios, computed from the same tokens.
- A palette change that breaks contrast fails CI.
