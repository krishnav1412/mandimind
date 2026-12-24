/**
 * Design tokens: the single source of truth for colour.
 *
 * `palette` is the brand palette from the build spec, unchanged. `derived` shades keep the
 * same OKLCH hue and chroma but move lightness, so that text and chart marks pass WCAG on
 * their theme's backgrounds (see docs/adr/0010-accessible-theme-shades.md). globals.css must
 * declare exactly these values; tokens.test.ts enforces that.
 */

export const palette = {
  soil: "#0F1A15",
  surface: "#16241D",
  line: "#24362C",
  paper: "#F7F6F2",
  ink: "#1C2621",
  forest: "#1F6B4F",
  turmeric: "#C8892B",
  masur: "#B4532F",
  sage: "#6E8F7A",
  slate: "#3B5566",
} as const;

export const derived = {
  /** Dark theme: lifted in OKLCH lightness to reach 4.5:1 on soil and surface. */
  forestLift: "#4D9577",
  masurLift: "#D16D49",
  slateLift: "#708C9F",
  /** Light theme: lowered in OKLCH lightness to reach 4.5:1 on paper and white. */
  turmericDeep: "#A06300",
  sageDeep: "#577763",
  /** Light theme panels and rules. */
  card: "#FFFFFF",
  rule: "#DAD7CE",
} as const;

export type SemanticRole =
  | "canvas"
  | "surface"
  | "rule"
  | "fg"
  | "muted"
  | "accent"
  | "up"
  | "down"
  | "dataMuted"
  | "dataSecondary"
  | "primary"
  | "onPrimary";

export type ThemeName = "dark" | "light";

export const themes: Record<ThemeName, Record<SemanticRole, string>> = {
  dark: {
    canvas: palette.soil,
    surface: palette.surface,
    rule: palette.line,
    fg: palette.paper,
    muted: palette.sage,
    accent: palette.turmeric,
    up: derived.forestLift,
    down: derived.masurLift,
    dataMuted: palette.sage,
    dataSecondary: derived.slateLift,
    primary: palette.forest,
    onPrimary: palette.paper,
  },
  light: {
    canvas: palette.paper,
    surface: derived.card,
    rule: derived.rule,
    fg: palette.ink,
    muted: derived.sageDeep,
    accent: derived.turmericDeep,
    up: palette.forest,
    down: palette.masur,
    dataMuted: palette.sage,
    dataSecondary: palette.slate,
    primary: palette.forest,
    onPrimary: palette.paper,
  },
};

/** CSS custom property that carries each semantic role. */
export const cssVar: Record<SemanticRole, string> = {
  canvas: "--mm-canvas",
  surface: "--mm-surface",
  rule: "--mm-rule",
  fg: "--mm-fg",
  muted: "--mm-muted",
  accent: "--mm-accent",
  up: "--mm-up",
  down: "--mm-down",
  dataMuted: "--mm-data-muted",
  dataSecondary: "--mm-data-secondary",
  primary: "--mm-primary",
  onPrimary: "--mm-on-primary",
};

/** Pairings the UI uses, and the WCAG minimum each must meet. */
export const contrastRequirements: ReadonlyArray<{
  fg: SemanticRole;
  bg: SemanticRole;
  min: number;
  use: string;
}> = [
  { fg: "fg", bg: "canvas", min: 4.5, use: "body text" },
  { fg: "fg", bg: "surface", min: 4.5, use: "body text on panels" },
  { fg: "muted", bg: "canvas", min: 4.5, use: "secondary text" },
  { fg: "muted", bg: "surface", min: 4.5, use: "secondary text on panels" },
  { fg: "accent", bg: "canvas", min: 4.5, use: "highlighted text" },
  { fg: "accent", bg: "surface", min: 4.5, use: "highlighted text on panels" },
  { fg: "up", bg: "canvas", min: 4.5, use: "rising figures" },
  { fg: "up", bg: "surface", min: 4.5, use: "rising figures on panels" },
  { fg: "down", bg: "canvas", min: 4.5, use: "falling figures" },
  { fg: "down", bg: "surface", min: 4.5, use: "falling figures on panels" },
  { fg: "dataMuted", bg: "canvas", min: 3, use: "chart marks" },
  { fg: "dataMuted", bg: "surface", min: 3, use: "chart marks on panels" },
  { fg: "dataSecondary", bg: "canvas", min: 3, use: "chart marks" },
  { fg: "dataSecondary", bg: "surface", min: 3, use: "chart marks on panels" },
  { fg: "onPrimary", bg: "primary", min: 4.5, use: "button label" },
];

export const spacing = [0, 4, 8, 12, 16, 20, 24, 32, 40, 48, 64, 80, 96] as const;
