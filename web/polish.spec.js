import { expect, test } from "@playwright/test";
import { placeLabels } from "./labels.js";

const area = { x0: 0, y0: 0, x1: 300, y1: 200 };
const at = (key, x, y) => ({ key, name: "Longer Name", x, y, r: 4 });
const apart = (a, b) =>
  a.x1 <= b.x0 || b.x1 <= a.x0 || a.y1 <= b.y0 || b.y1 <= a.y0;

const round = (d) => ({
  x0: d.x - d.r,
  x1: d.x + d.r,
  y0: d.y - d.r,
  y1: d.y + d.r,
});

test("names stay inside the plot and off each other and the dots", () => {
  const items = [
    at("a", 295, 100),
    at("b", 285, 114),
    at("c", 4, 196),
    at("d", 150, 4),
  ];
  const placed = placeLabels(items, items, area);
  expect(placed.map((p) => p.key)).toEqual(["a", "b", "c", "d"]);
  for (const [i, { box }] of placed.entries()) {
    expect(box.x0).toBeGreaterThanOrEqual(area.x0);
    expect(box.x1).toBeLessThanOrEqual(area.x1);
    expect(box.y0).toBeGreaterThanOrEqual(area.y0);
    expect(box.y1).toBeLessThanOrEqual(area.y1);
    for (const q of placed.slice(i + 1)) expect(apart(box, q.box)).toBe(true);
    for (const d of items) expect(apart(box, round(d))).toBe(true);
  }
  const dots = [at("a", 100, 100), at("b", 130, 100)]; // right of a is taken by a dot
  expect(placeLabels([dots[0]], dots, area)[0].at.anchor).toBe("end");
  expect(placeLabels([dots[0]], dots, area, { taken: [area] })).toEqual([]);
});

test("in a crowd only a chosen point gets its name", () => {
  const crowd = Array.from({ length: 600 }, (_, i) =>
    at(i, (i % 30) * 10, Math.floor(i / 30) * 10),
  );
  const middle = crowd[315];
  expect(placeLabels([middle], crowd, area, { most: 2 })).toEqual([]);
  expect(placeLabels([middle], crowd, area)).toHaveLength(1);
});

test("one player still has the line to compare with, and shows focus", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.locator(".plot circle").first()).toBeVisible();
  const names = await page
    .locator(".plot circle")
    .evaluateAll((all) => all.map((c) => c.getAttribute("aria-label")));
  expect(names.length).toBeGreaterThan(5);
  for (const name of names) {
    await page.getByRole("searchbox").fill(name);
    await expect(page.locator(".plot circle")).toHaveCount(1);
    const long = await page
      .locator(".plot .reference")
      .evaluate((line) => line.getTotalLength());
    expect(long, name).toBeGreaterThan(200);
  }
  const dot = page.locator('.plot circle[aria-pressed="true"]');
  await page.getByRole("searchbox").focus();
  while (!(await dot.evaluate((d) => d === document.activeElement)))
    await page.keyboard.press("Shift+Tab");
  await expect(dot).toHaveCSS("stroke", "rgb(13, 18, 32)");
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
  "/research/sleeper",
  "/research/roster",
  "/research/props",
  "/research/ratings",
  "/research/movers",
  "/research/season",
  "/research/live",
];
for (const width of [390, 1100, 1440])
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
      const menu = await page
        .locator("nav a")
        .evaluateAll((all) => all.map((a) => a.getBoundingClientRect().top));
      expect(new Set(menu).size, url).toBe(1);
    }
    expect(errors).toEqual([]);
  });

test("the front page opens with the lead, its chart and its player", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await expect(page.locator(".delta")).toHaveText(
    /^([+−]\d+\.\d (above|below)|Level with) projection$/,
  );
  // the banner over invented data is not on the real page
  const main = await page.locator("main").boundingBox();
  const header = await page.locator("header").boundingBox();
  const extra = main.y - (header.y + header.height + 30);
  for (const part of [".front .marker", ".delta"]) {
    const box = await page.locator(part).boundingBox();
    expect(box.y + box.height - extra, part).toBeLessThan(900);
  }
  expect(await page.locator(".plot .outlier").count()).toBeGreaterThan(0);
  await expect(page.locator(".stories article")).toHaveCount(3);
});

test("the mark, the emblem and the row move to the chosen player", async ({
  page,
}) => {
  await page.goto("/");
  const marker = page.locator(".marker");
  const emblem = page.locator(".emblem");
  await page.locator("tbody").getByText("Miles Wells").click();
  const dot = page.locator('.front circle[aria-label="Miles Wells"]');
  for (const at of ["cx", "cy"])
    await expect(marker).toHaveAttribute(at, await dot.getAttribute(at));
  await expect(emblem).toHaveAttribute("aria-label", /^Miles Wells’s skills/);
  // a player with too few minutes gets no petals rather than the last player's
  await page.getByLabel("Minutes played").selectOption("0");
  await page.locator("tbody").getByText("Jules Price").click();
  await expect(emblem).toHaveAttribute("aria-label", /too few minutes/);
  await expect(page.locator(".emblem .percentile")).toHaveCount(0);
});

test("a profile that does not load is not called too few minutes", async ({
  page,
}) => {
  await page.route(/api\/players\/\d+/, (r) =>
    r.fulfill({ status: 503, json: { detail: "down" } }),
  );
  await page.goto("/");
  await expect(page.locator(".drawn")).toContainText("did not load");
  await expect(page.locator(".drawn")).not.toContainText("Too few");
});

test("a dot under the pointer says who it is", async ({ page }) => {
  await page.goto("/");
  // the page may still settle after the first try, and the dot move away from the pointer
  await expect(async () => {
    await page.locator('.front circle[aria-label="Kai Reid"]').hover();
    await expect(page.locator(".hint-card")).toContainText("Kai Reid", {
      timeout: 500,
    });
  }).toPass();
  await page.locator("h1").hover();
  await expect(page.locator(".hint-card")).toHaveCount(0);
});

test("the lead stays when the table is filtered, and the header on scroll", async ({
  page,
}) => {
  await page.goto("/");
  const lead = await page.locator("h1").textContent();
  await page.getByRole("searchbox").fill("Kai Reid");
  await expect(page.locator("aside")).toContainText("Kai Reid");
  await expect(page.locator("h1")).toHaveText(lead);
  await page.evaluate(() => scrollTo(0, 600));
  await expect(page.locator("header")).toBeInViewport();
});

test("the front page stands without its smaller stories", async ({ page }) => {
  await page.route(/api\/(season|movers|games)/, (r) =>
    r.fulfill({ status: 404, json: { detail: "none" } }),
  );
  await page.goto("/");
  await expect(page.locator("tbody tr").first()).toBeVisible();
  await expect(page.locator(".stories article")).toHaveCount(0);
  await expect(page.locator(".stories")).toBeHidden();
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
