import { test, expect } from "@playwright/test";

const picker = (page) => page.getByLabel("Season", { exact: false }).first();

for (const width of [390, 1280])
  test(`a finished season at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/");
    await picker(page).selectOption("2025");
    await expect(page).toHaveURL(/\?season=2025$/);
    // Ellis Cole leads this season, and did not then
    await expect(page.locator("h1")).toHaveText(
      "Miles Wells was the best player of 2025–26.",
    );
    await expect(page.locator("main")).toContainText("worth the most wins");
    await expect(page.locator("tbody")).not.toContainText("Kai Reid");
    await page.getByRole("link", { name: "View profile" }).click();
    await expect(page).toHaveURL(/\/players\/1\?season=2025$/);
    await expect(
      page.getByRole("heading", { name: "Impact in 2025–26" }),
    ).toBeVisible();
    await expect(page.locator("main")).not.toContainText("this season");
    const wide = await page.evaluate(
      () => document.documentElement.scrollWidth,
    );
    expect(wide).toBeLessThanOrEqual(width);
    // the menu stays in the chosen season
    await page.getByRole("link", { name: "Teams", exact: true }).click();
    await expect(page.locator("h1")).toHaveText("The teams of 2025–26");
    await page.locator("tbody a").first().click();
    await expect(page).toHaveURL(/season=2025$/);
    await picker(page).selectOption("2026");
    await expect(page).not.toHaveURL(/season/);
  });

test("pages without a past say so", async ({ page }) => {
  for (const path of [
    "/forecasts",
    "/forecasts/0022600500",
    "/research/live",
    "/research/season",
    "/research/roster",
    "/research/props",
    "/research/ratings",
    "/research/sleeper",
    "/track-record", // its forecasts start later
  ]) {
    await page.goto(path + "?season=2017");
    await expect(page.locator("h1")).toContainText("nothing for 2017–18");
    await expect(page.locator("main")).toContainText("Show this season");
    await expect(page.locator("table")).toHaveCount(0);
  }
  await page.goto("/teams?season=1999");
  await expect(page.locator("h1")).toHaveText("No pages for 1999–00");
  await page.goto("/players/3?season=2025");
  await expect(page.locator("h1")).toHaveText(
    "No rating for this player in 2025–26",
  );
});

test("the other pages of a finished season", async ({ page }) => {
  await page.goto("/track-record?season=2025");
  await expect(page.locator("main")).toContainText("tuned on past seasons");
  await expect(page.locator("main")).not.toContainText("betting market");
  await page.goto("/research/movers?season=2025");
  await expect(page.locator("h1")).toContainText("fell in 2025–26");
  await page.goto("/research/fantasy?season=2025");
  await expect(page.getByLabel("Stats for")).toHaveValue("season");
  await expect(page.locator("main")).toContainText(
    "Nothing here is a forecast",
  );
  await expect(page.locator("main")).not.toContainText("Today’s openings");
  await page.goto("/research?season=2025");
  await expect(page.locator("article")).toHaveCount(4);
  await page.locator('article a[href^="/explore"]').click();
  await expect(page).toHaveURL(/table=past_seasons.*season:is:2025/);
  await page.locator("tbody a").first().click();
  await expect(page).toHaveURL(/\/players\/1\?season=2025$/);
  await page.goto("/explore?season=2017");
  await expect(page).toHaveURL(/table=past_seasons.*season:is:2017/);
});

test("without past seasons there is no picker", async ({ page }) => {
  await page.route("**/api/seasons", (r) =>
    r.fulfill({ json: { seasons: [], forecasts_from: null } }),
  );
  await page.goto("/");
  await expect(page.locator("h1")).toBeVisible();
  await expect(page.locator(".stamp select")).toHaveCount(0);
});
