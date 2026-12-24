import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

/**
 * Visual smoke test for every page, in both themes, on desktop and mobile.
 * Screenshots go to MM_SCREENSHOT_DIR (default test-results/screenshots) so they can be
 * reviewed; `make screenshots` copies them into docs/screenshots/.
 */

const SCREENSHOT_DIR = process.env.MM_SCREENSHOT_DIR ?? join(__dirname, "..", "test-results", "screenshots");
mkdirSync(SCREENSHOT_DIR, { recursive: true });

const PAGES = [
  { path: "/", slug: "status", heading: "System status" },
  { path: "/design", slug: "design", heading: "Design system" },
] as const;

const THEMES = ["dark", "light"] as const;

/** Console errors we expect while the API is down: the browser reports the refused request. */
const EXPECTED_CONSOLE = [/Failed to load resource/, /ERR_CONNECTION_REFUSED/];

async function open(page: Page, path: string, theme: (typeof THEMES)[number]) {
  await page.addInitScript((t) => localStorage.setItem("mm-theme", t), theme);
  await page.goto(path);
}

for (const p of PAGES) {
  for (const theme of THEMES) {
    test(`${p.slug} renders in ${theme}`, async ({ page }, info) => {
      const errors: string[] = [];
      page.on("console", (m) => {
        if (m.type() === "error" && !EXPECTED_CONSOLE.some((re) => re.test(m.text()))) errors.push(m.text());
      });
      page.on("pageerror", (e) => errors.push(e.message));

      await open(page, p.path, theme);
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      await expect(page.getByRole("heading", { level: 1, name: p.heading })).toBeVisible();

      if (p.slug === "status") {
        // Never stuck on the skeleton: it resolves to a report (API up) or an alert (API down).
        await expect(page.getByLabel("Loading service status")).toHaveCount(0, { timeout: 15_000 });
        const apiDown = page.getByRole("alert").filter({ hasText: "The API did not answer" });
        await expect(apiDown.or(page.getByRole("region", { name: "Database" }))).toBeVisible();
      }

      await page.evaluate(() => document.fonts.ready);
      await page.screenshot({
        path: join(SCREENSHOT_DIR, `${p.slug}-${theme}-${info.project.name}.png`),
        fullPage: true,
      });

      const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
      expect(axe.violations.map((v) => `${v.id}: ${v.help}`)).toEqual([]);
      expect(errors).toEqual([]);
    });
  }
}

test("theme toggle switches and persists", async ({ page }) => {
  await page.goto("/design"); // no stored choice: dark is the default
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: "Switch to light theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
});

test("keyboard users can skip to content", async ({ page }) => {
  await open(page, "/", "dark");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
});
