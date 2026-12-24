import { expect, test } from "@playwright/test";
import { best } from "./sleeper.js";

test("a week in a Lock-In league", async ({ page }) => {
  await page.goto("/research");
  await page.getByRole("link", { name: /^Sleeper/ }).click();
  await expect(page.locator("h1")).toHaveText("Lock in Ellis Cole’s 60.");
  await expect(page.locator(".lede")).toContainText("locked 1 of 4 starters");
  const row = (name) =>
    page.locator("table").first().locator("tr", { hasText: name });
  await expect(row("Ellis Cole")).toContainText("Lock it in");
  await expect(row("Ellis Cole")).toContainText("Fri 6:00 PM ET, vs DET");
  await expect(row("Miles Wells")).toContainText("Wait");
  await expect(row("Leon West")).toContainText("Locked");
  await expect(row("Kai Reid")).toContainText("Sitting out");
  await expect(page.locator("main")).toContainText(
    "Start Jules Price instead of Kai Reid (Out now).",
  );
});

test("pickups follow the span, the drop and the position", async ({ page }) => {
  await page.goto("/research/sleeper");
  const table = page.locator("table").nth(1);
  await expect(table.locator("tbody tr")).toHaveCount(3);
  await expect(table).not.toContainText("Nico Hill"); // on the rival's roster
  await page.getByLabel("Position").selectOption("C");
  await expect(table.locator("tbody tr")).toHaveCount(1);
  await expect(table).toContainText("Toby Moss");
  await page.getByLabel("Position").selectOption("");
  await page.getByLabel("Drop").selectOption({ label: "Miles Wells" });
  for (const cell of await table.locator("tbody tr").all())
    await expect(cell).toContainText("Miles Wells");
  await page.getByLabel("Best for").selectOption("season");
  await expect(table.locator("tbody b").first()).toBeVisible();
});

test("the drop is the worse player when two are nearly equal", () => {
  const drops = [
    { sid: "a", season: 22 },
    { sid: "b", season: 17 },
    { sid: "c", season: 5 },
  ];
  const gains = {
    a: { week: 10, next: 1, season: 0 },
    b: { week: 9.5, next: 1, season: 0 },
    c: { week: 12, next: 1, season: -3 }, // costs too much later
  };
  expect(best({ gains }, "week", drops).drop.sid).toBe("b");
  expect(best({ gains }, "week", drops, "c").week).toBe(12);
  expect(best({ gains: { c: gains.c } }, "week", drops)).toBeNull();
});

test("without a key the page says that locks are unknown", async ({ page }) => {
  await page.route("**/api/sleeper*", async (route) => {
    const answer = await route.fetch();
    await route.fulfill({
      json: { ...(await answer.json()), knows_locks: false },
    });
  });
  await page.goto("/research/sleeper");
  await expect(page.locator("main")).toContainText("Locks are unknown.");
});

test("a league that cannot be read asks for another", async ({ page }) => {
  await page.goto("/research/sleeper?username=nobody");
  await expect(page.getByRole("alert")).toContainText("Nobody called nobody");
  await page.getByLabel("League id").fill("123");
  await page.getByLabel("Sleeper name").fill("tester");
  await page.getByRole("button", { name: "Open" }).click();
  await expect(page).toHaveURL(/league=123&username=tester/);
  await expect(page.locator("h1")).toContainText("Lock in");
});
