import { expect, test } from "@playwright/test";
import { placeLabels } from "./labels.js";

const area = { x0: 0, y0: 0, x1: 300, y1: 200 };
const at = (key, x, y) => ({ key, name: "Longer Name", x, y, r: 4 });
const apart = (a, b) =>
  a.x1 <= b.x0 || b.x1 <= a.x0 || a.y1 <= b.y0 || b.y1 <= a.y0;

test("names stay inside the plot and off each other and the dots", () => {
  const items = [at("a", 295, 100), at("b", 285, 104), at("c", 4, 196)];
  const placed = placeLabels(items, items, area);
  expect(placed.map((p) => p.key)).toEqual(["a", "b", "c"]);
  for (const [i, p] of placed.entries()) {
    expect(p.box.x0).toBeGreaterThanOrEqual(0);
    expect(p.box.x1).toBeLessThanOrEqual(300);
    expect(p.box.y1).toBeLessThanOrEqual(200);
    for (const q of placed.slice(i + 1)) expect(apart(p.box, q.box)).toBe(true);
  }
  const dots = [at("a", 100, 100), at("b", 130, 100)]; // right of a is taken by a dot
  expect(placeLabels([dots[0]], dots, area)[0].at.anchor).toBe("end");
  expect(placeLabels([dots[0]], dots, area, { taken: [area] })).toEqual([]);
});

const pages = [
  "/",
  "/teams",
  "/forecasts",
  "/track-record",
  "/research",
  "/explore",
  "/research/styles",
  "/research/fantasy",
  "/research/roster",
  "/research/props",
  "/research/ratings",
  "/research/movers",
  "/research/season",
  "/research/live",
];
for (const width of [390, 1440])
  test(`every page fits and is quiet at ${width}`, async ({ page }) => {
    const errors = [];
    page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
    page.on("pageerror", (e) => errors.push(String(e)));
    await page.setViewportSize({ width, height: 900 });
    for (const url of pages) {
      await page.goto(url);
      await expect(page.locator("h1")).toBeVisible();
      await page.waitForLoadState("networkidle");
      const wide = await page.evaluate(
        () => document.documentElement.scrollWidth - innerWidth,
      );
      expect(wide, url).toBeLessThanOrEqual(0);
    }
    expect(errors).toEqual([]);
  });

test("the front page shows the story and the first rows without scrolling", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await expect(page.locator(".delta")).toHaveText(
    /^([+−]\d+\.\d (above|below)|Level with) projection$/,
  );
  const row = await page.locator("tbody tr").nth(1).boundingBox();
  // the banner over invented data is not on the real page
  const banner = await page.locator("main").boundingBox();
  const header = await page.locator("header").boundingBox();
  const extra = banner.y - (header.y + header.height + 20);
  expect(row.y + row.height - extra).toBeLessThan(900);
  expect(await page.locator(".plot .outlier").count()).toBeGreaterThan(0);
});

test("a team without a clear gain is folded away", async ({ page }) => {
  await page.route("**/api/fantasy*", async (route) => {
    const data = await (await route.fetch()).json();
    data.alerts.push({ ...data.alerts[0], team: "BOS", gains: [] });
    await route.fulfill({ json: data });
  });
  await page.goto("/research/fantasy");
  await expect(page.locator(".openings")).toHaveCount(1);
  await expect(page.locator(".openings th")).toHaveText([
    "Player",
    "+Min",
    "+Pts",
    "+Reb",
    "+Ast",
  ]);
  await expect(page.locator("details li a")).toBeHidden();
  await page.getByText("1 team with someone out").click();
  await expect(page.locator("details li a")).toBeVisible();
});
