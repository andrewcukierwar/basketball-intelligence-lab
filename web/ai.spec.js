import { expect, test } from "@playwright/test";
import { markdown, words } from "./ai.js";

test.use({ permissions: ["clipboard-read", "clipboard-write"] });

async function copied(page, address) {
  await page.goto(address);
  await page.getByRole("button", { name: "Copy for AI" }).first().click();
  await expect(page.getByText("Copied", { exact: true })).toBeVisible();
  return page.evaluate(() => navigator.clipboard.readText());
}

test("a copied table keeps what the page shows", () => {
  const text = markdown(
    [
      { key: "name", title: "Name" },
      { key: "net", title: ["Net ", { props: { children: "±" } }] },
      { key: "spark", title: "", fixed: true },
    ],
    [{ name: "A | B\nC", net: 0, spark: {} }],
  );
  expect(text).toBe("| Name | Net ± |\n| --- | --- |\n| A \\| B C | 0 |");
  expect(words([null, false, 0, "x"])).toBe("0x");
  const long = Array.from({ length: 201 }, (_, i) => ({ name: `${i}` }));
  expect(markdown([{ key: "name", title: "Name" }], long)).toContain(
    "(The first 200 of 201 rows.)",
  );
});

test("every main table and page can be copied with its edition", async ({
  page,
  request,
}) => {
  const edition = await (await request.get("/api/edition")).json();
  for (const [address, kind] of [
    ["/", "Model estimates"],
    ["/teams", "Model estimates"],
    ["/forecasts", "Model estimates"],
    ["/research/season", "Model estimates"],
    ["/research/fantasy", "Model estimates"],
    ["/track-record", "How earlier forecasts"],
    ["/research/ratings", "How earlier forecasts"],
  ]) {
    const text = await copied(page, address);
    expect(text, address).toMatch(/^# .+\n\n\*\*INVENTED TEST DATA/);
    expect(text, address).toContain(kind);
    expect(text, address).toContain(
      `${edition.day} edition (${edition.id || "no id"})`,
    );
    expect(text, address).not.toMatch(/undefined|\[object Object\]|NaN/);
  }
});

test("copied cells hold what the page shows", async ({ page }) => {
  for (const address of ["/research/season", "/research/fantasy"]) {
    const text = await copied(page, address);
    const copy = text
      .split("\n")
      .filter((l) => l.startsWith("| "))
      .slice(2)
      .map((l) => l.slice(2, -2).split(" | "));
    const shown = await page
      .locator("table")
      .last()
      .locator("tbody tr")
      .evaluateAll((rows) =>
        rows.map((r) =>
          [...r.cells].map((c) => c.textContent.replace(/\s+/g, " ").trim()),
        ),
      );
    expect(copy, address).toEqual(shown);
    expect(
      shown[0].every((c) => c),
      address,
    ).toBe(true);
  }
  expect(await copied(page, "/research/fantasy")).toContain("Nine categories");
  await page.getByLabel("League").selectOption("points");
  await page.getByRole("button", { name: "Copy for AI" }).first().click();
  await expect
    .poll(() => page.evaluate(() => navigator.clipboard.readText()))
    .toContain("Points for each stat: ");
});

test("a query that joins hindsight with estimates cannot be copied", async ({
  page,
}) => {
  const link = (sql) =>
    page.goto("/explore?sql=" + encodeURIComponent(sql) + "&view=table");
  await link("SELECT name, war FROM players");
  await expect(page.locator("tbody tr").first()).toBeVisible({
    timeout: 30_000,
  });
  const button = page.getByRole("button", { name: "Copy for AI" });
  await expect(button).toBeVisible();
  await link(
    "SELECT p.war AS a, h.war_so_far AS b FROM players p JOIN hindsight h USING (player_id)",
  );
  await expect(page.locator("tbody tr").first()).toBeVisible({
    timeout: 30_000,
  });
  await expect(
    page.getByText("“Copy for AI” and saving are off"),
  ).toBeVisible();
  await expect(button).toHaveCount(0);
  await link("SELECT war_so_far FROM hindsight");
  await expect(page.locator("tbody tr").first()).toBeVisible({
    timeout: 30_000,
  });
  await button.click();
  await expect
    .poll(() => page.evaluate(() => navigator.clipboard.readText()))
    .toContain("HINDSIGHT");
});

test("a copied table follows the filter", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("searchbox").fill("nyk");
  await expect(page.locator("tbody tr")).toHaveCount(2);
  await page.getByRole("button", { name: "Copy for AI" }).last().click();
  await expect(page.getByText("Copied", { exact: true })).toBeVisible();
  const text = await page.evaluate(() => navigator.clipboard.readText());
  expect(text.match(/^\| /gm)).toHaveLength(4); // the names, the line and two players
});

test("a copied profile puts hindsight last, under its warning", async ({
  page,
  request,
}) => {
  const { players } = await (await request.get("/api/players")).json();
  await page.goto(`/players/${players[0].id}`);
  await page.getByRole("button", { name: "Copy for AI" }).first().click();
  await expect(page.getByText("Copied", { exact: true })).toBeVisible();
  const text = await page.evaluate(() => navigator.clipboard.readText());
  const [ahead, back] = text.split("## What actually happened");
  expect(text).toContain(`# ${players[0].name}: JALEN profile`);
  expect(back).toContain("HINDSIGHT");
  expect(ahead).not.toMatch(/happened|"credit"|hindsight/i);
  JSON.parse(ahead.match(/```json\n(.+)\n```/)[1]);
  JSON.parse(back.match(/```json\n(.+)\n```/)[1]);
});

test("llms.txt and the OpenAPI file are served by the site", async ({
  request,
}) => {
  const guide = await (await request.get("/llms.txt")).text();
  expect(guide).toMatch(/^# BILL/);
  const { paths } = await (await request.get("/api/openapi.json")).json();
  expect(Object.keys(paths).length).toBeGreaterThan(10);
  for (const path of Object.keys(paths)) expect(guide).toContain(path);
});

test("a copied table says which numbers are per game", async ({ page }) => {
  const button = page.getByRole("button", { name: "Copy for AI" }).first();
  const text = () => page.evaluate(() => navigator.clipboard.readText());
  await page.goto("/");
  await button.click();
  await expect
    .poll(text)
    .toContain("Offense, defense and impact are points per game;");
  expect(await text()).toContain("unless this page says per game");
  await page.getByLabel("Count").selectOption("");
  await button.click();
  await expect
    .poll(text)
    .toContain("Offense, defense and impact are points per 100 possessions;");
});
