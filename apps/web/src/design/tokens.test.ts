import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import { contrastRatio, oklabDistance, simulate, type Deficiency } from "./color";
import { contrastRequirements, cssVar, palette, themes, type ThemeName } from "./tokens";

const css = readFileSync(join(__dirname, "..", "app", "globals.css"), "utf8");

/** Pull `--name: value;` declarations out of one selector block of globals.css. */
function declarations(selector: string): Record<string, string> {
  const start = css.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`selector ${selector} not found in globals.css`);
  const body = css.slice(start, css.indexOf("}", start));
  const out: Record<string, string> = {};
  for (const m of body.matchAll(/(--[\w-]+):\s*([^;]+);/g)) out[m[1]] = m[2].trim();
  return out;
}

describe("contrast ratio maths", () => {
  it("matches the WCAG reference values", () => {
    expect(contrastRatio("#000000", "#FFFFFF")).toBeCloseTo(21, 5);
    expect(contrastRatio("#777777", "#FFFFFF")).toBeCloseTo(4.48, 2);
    expect(contrastRatio("#FFFFFF", "#FFFFFF")).toBe(1);
  });
});

describe.each(["dark", "light"] as ThemeName[])("%s theme", (theme) => {
  const t = themes[theme];

  it.each(contrastRequirements)("$fg on $bg meets $min:1 ($use)", ({ fg, bg, min }) => {
    expect(contrastRatio(t[fg], t[bg])).toBeGreaterThanOrEqual(min);
  });

  it("globals.css declares exactly these values", () => {
    const decl = declarations(`[data-theme="${theme}"]`);
    for (const [role, hex] of Object.entries(t)) {
      expect(decl[cssVar[role as keyof typeof cssVar]]?.toUpperCase(), role).toBe(hex.toUpperCase());
    }
  });

  // Up and down stay distinguishable (well above a just-noticeable difference of ~0.02) under
  // each colour-vision deficiency. It is still a weak signal, so the UI always pairs it with a
  // sign and an arrow glyph and never relies on colour alone.
  it.each(["protan", "deutan", "tritan"] as Deficiency[])("up and down stay apart under %s", (kind) => {
    expect(oklabDistance(simulate(t.up, kind), simulate(t.down, kind))).toBeGreaterThan(0.04);
  });
});

it("the brand palette is declared in :root unchanged", () => {
  const decl = declarations(":root");
  for (const [name, hex] of Object.entries(palette)) {
    expect(decl[`--palette-${name}`]?.toUpperCase(), name).toBe(hex);
  }
});
