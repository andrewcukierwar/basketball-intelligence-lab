import { expect, test } from "@playwright/test";
import { aged, followed, later, nearest, open } from "./styles.js";

const style = (...v) => v;
const row = (id, season, style, more) => ({
  key: `${id}-${season}`,
  id,
  season,
  style,
  age: 25,
  net: 0,
  ...more,
});

test("closeness counts only what is set, once per player", () => {
  const rows = [
    row(1, 2020, style(0, 0)),
    row(1, 2021, style(0.1, 0)),
    row(2, 2020, style(1, 0)),
    row(3, 2020, style(0, 9), { age: null }),
  ];
  const wish = { style: [0, null], age: null };
  expect(nearest(rows, wish).map((r) => [r.key, r.similarity])).toEqual([
    ["1-2020", 100],
    ["3-2020", 100],
    ["2-2020", 61],
  ]);
  // Age counts like one more number, and an unknown age like eight years.
  expect(
    nearest(rows, { style: [0, 0], age: 29 }).map((r) => r.similarity),
  ).toEqual([78, 61, 0]);
  expect(nearest(rows, wish, { without: 1, count: 1 })[0].id).toBe(3);
  expect(nearest(rows, { style: [null, null], age: null })).toEqual([]);
});

test("later years tell a missed season from one still to come", () => {
  const rows = [
    row(1, 2022, [0], { net: 2 }),
    row(1, 2024, [0], { net: 1 }),
    row(1, 2025, [0], { net: null }), // played, but has no rating
    row(1, 2026, [0], { net: 9 }), // this season, not finished
    row(2, 2023, [0.1], { net: 3 }),
    row(2, 2024, [0.1], { net: 1 }),
    row(3, 2025, [0], { net: 1 }), // nothing after it yet
    row(4, 2015, [0], { net: null }),
  ];
  expect(later(rows, rows[0], 2026)).toEqual({
    later: [2, null, 1, null, undefined, undefined],
    played: [true, false, true, true, undefined, undefined],
  });
  const comps = followed(rows, { style: [0], age: null }, 2026);
  expect(comps.map((c) => c.key)).toEqual(["1-2022", "2-2023"]);
  expect(aged(comps).slice(0, 4)).toEqual([
    { year: 1, possible: 2, played: 1, change: -2 },
    { year: 2, possible: 2, played: 1, change: -1 },
    { year: 3, possible: 1, played: 1, change: null },
    { year: 4, possible: 0, played: 0, change: null },
  ]);
});

for (const width of [390, 1280])
  test(`player styles at ${width}`, async ({ page, request }) => {
    const data = await (await request.get("/api/styles")).json();
    const rows = open(data);
    const now = rows.filter((r) => r.season === data.season);
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/research/styles");
    const dots = page.locator(".styles circle");
    await expect(dots).toHaveCount(now.length);
    const best = now.reduce((a, b) => (b.net > a.net ? b : a));
    await expect(page.locator("aside h2")).toHaveText(best.name);
    await expect(page.locator(".styles .close")).toHaveCount(5);
    // Filters
    await page.getByLabel("Team").selectOption("NYK");
    await expect(dots).toHaveCount(now.filter((r) => r.team === "NYK").length);
    await page.getByLabel(/^Type/).selectOption("Lead guard");
    await expect(dots).toHaveCount(
      now.filter((r) => r.team === "NYK" && r.type.name === "Lead guard")
        .length,
    );
    await page.getByLabel(/^Type/).selectOption("");
    await page.getByLabel("Season").selectOption("2018");
    await expect(page.getByLabel("Team")).toHaveValue("");
    const then = rows.filter((r) => r.season === 2018);
    await expect(dots).toHaveCount(then.length);
    await page.getByLabel("Minutes").selectOption("1000");
    await expect(dots).toHaveCount(
      then.filter((r) => r.minutes >= 1000).length,
    );
    await page.getByLabel("Minutes").selectOption("0");
    await page.getByLabel("Color by").selectOption("age");
    await expect(page.locator(".legend span")).toHaveCount(5);
    // A dot from the past, then a link to it
    const old = then.at(-1);
    await page.locator(`circle[aria-label="${old.name}"]`).focus();
    await page.keyboard.press("Enter");
    await expect(page.locator("aside h2")).toHaveText(old.name);
    expect(page.url()).toContain(`?player=${old.id}-2018`);
    await page.reload();
    await expect(page.locator("aside h2")).toHaveText(old.name);
    await expect(page.getByLabel("Season")).toHaveValue("2018");
    // Dials: one that moves makes a style of your own
    await page.getByRole("button", { name: "Set all to any" }).click();
    await expect(page.locator("aside")).toContainText("Pick a player");
    await expect(
      page.getByRole("heading", { name: "Closest past seasons" }),
    ).toHaveCount(0);
    await page.getByRole("slider", { name: "Usage" }).fill("1");
    await expect(page.locator("aside h2")).toHaveText("Your own style");
    await expect(page.locator(".styles .name")).toHaveText("Your style");
    const wish = { style: data.style.map((_, i) => (i ? null : 1)), age: null };
    const [first] = nearest(rows, wish, { keep: (r) => r.season < 2026 });
    const table = page
      .locator("section", { hasText: "Closest past seasons" })
      .locator("tbody tr");
    await expect(table).toHaveCount(10);
    await expect(table.first()).toContainText(first.name);
    await page.getByRole("button", { name: "Any usage" }).click();
    await expect(page.locator("aside")).toContainText("Pick a player");
    // Search, without accents or case
    await page.getByLabel("Season").selectOption("2026");
    await page.getByLabel("Find a player").fill("ELLIS");
    await page.locator(".finder button").click();
    await expect(page.locator("aside h2")).toHaveText("Ellis Cole");
    await expect(page.getByLabel("Find a player")).toHaveValue("");
    await expect(
      page.getByRole("heading", { name: "How players like this aged" }),
    ).toBeVisible();
    await expect(page.getByText("history, not a forecast")).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(width);
  });

test("a link to someone who is not on the map says so", async ({ page }) => {
  for (const bad of ["999999999", "abc", "1-1990", ""]) {
    await page.goto(`/research/styles?player=${bad}`);
    await expect(page.getByRole("alert")).toContainText("not on the map");
    await expect(page.locator("aside h2")).toHaveText("Your own style");
  }
  await page.locator(".styles circle").first().click({ force: true });
  await expect(page.getByRole("alert")).toHaveCount(0);
});
