import { expect, test } from "@playwright/test";
import {
  csv,
  axis,
  groups,
  mayRead,
  ready,
  PRESETS,
  read,
  schemaText,
  select,
  sqlOf,
  write,
} from "./explore.js";

const cells = (page, n) =>
  page.locator(`tbody tr td:nth-child(${n})`).allTextContents();
async function ask(page, sql) {
  await page.getByLabel(/^SQL/).fill(sql);
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.locator("[data-asked]")).toHaveAttribute(
    "data-asked",
    sql,
    {
      timeout: 30_000,
    },
  );
}

test("an address keeps every choice, and drops what it does not know", async ({
  request,
}) => {
  const { tables } = await (await request.get("/api/explore")).json();
  for (const { state } of PRESETS)
    expect(read(write(state), tables)).toEqual({
      ...state,
      table: "players",
      ...(state.sql == null && { table: state.table }),
    });
  const odd = {
    ...PRESETS[0].state,
    filters: [{ column: "name", op: "has", value: "O'Neal: 100% & más" }],
    sort: { key: "age", dir: 1 },
  };
  expect(read(write(odd), tables)).toEqual(odd);
  const old = read(
    "?table=gone&view=constructor&x=gone&filter=gone:ge:1&filter=age:near:3&filter=team:constructor:NYK&filter=minutes:has:.0&sort=gone:up",
    tables,
  );
  expect(old).toEqual({
    table: "players",
    sql: null,
    view: "table",
    x: "",
    y: "",
    color: "",
    size: "",
    sort: null,
    filters: [],
  });
});

test("filters, order, axes and groups", () => {
  const columns = [
    ["name", "text"],
    ["n", "number"],
    ["day", "date"],
  ].map(([name, type]) => ({ name, type }));
  const data = {
    columns: ["name", "n", "day"],
    values: [
      ["Ann", 'B "x"', null, "Cy"],
      [2, null, 10, -1],
      ["2026-11-01", "2026-12-01", null, "2026-10-01"],
    ],
  };
  const got = (filters, sort = null) =>
    select(data, columns, { filters, sort }).map((r) => r.n);
  expect(got([], { key: "n", dir: -1 })).toEqual([10, 2, -1, null]);
  expect(got([], { key: "n", dir: 1 })).toEqual([-1, 2, 10, null]);
  expect(got([{ column: "n", op: "ge", value: "2" }])).toEqual([2, 10]);
  expect(got([{ column: "n", op: "ge", value: "" }])).toHaveLength(4); // not typed yet
  expect(got([{ column: "n", op: "le", value: "abc" }])).toHaveLength(4);
  expect(got([{ column: "name", op: "has", value: "AN" }])).toEqual([2]);
  expect(got([{ column: "name", op: "not", value: "Ann" }])).toEqual([
    null,
    -1,
  ]); // an empty name is neither
  expect(got([{ column: "day", op: "ge", value: "2026-11-01" }])).toEqual([
    2,
    null,
  ]);
  for (const [day, used] of [
    ["2026-02-28", true],
    ["2026-02-30", false],
    ["2026-13-01", false],
    ["soon", false],
  ])
    expect(ready({ op: "ge", value: day }, columns[2])).toBe(used);
  expect(
    mayRead(
      "SELECT * FROM query_table(if(random() < 0.5, 'a', 'b'))",
      ["hindsight"],
      [],
    ),
  ).toBe(true);
  expect(
    mayRead("SELECT 1 AS queries FROM players", ["hindsight"], ["players"]),
  ).toBe(false);
  expect(csv(data).split("\n")[2]).toBe('"B ""x""",,"2026-12-01"');
  expect(axis(-3.2, 9.7, 6).at).toEqual([-5, 0, 5, 10]);
  expect(axis(0, 1000, 5).at).toEqual([0, 200, 400, 600, 800, 1000]);
  expect(axis(0.31, 0.44, 5)).toEqual({
    at: [0.3, 0.35, 0.4, 0.45],
    digits: 2,
  });
  expect(axis(4, 4).at.length).toBeGreaterThan(2);
  expect(groups(["b", "a", "b", null, "c", "d", "d", "c"])).toEqual([
    "b",
    "c",
    "d",
  ]);
});

for (const width of [390, 1280])
  test(`explore at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto("/research");
    await page.getByRole("link", { name: "Explore the numbers" }).click();
    for (const { name, state } of PRESETS) {
      await page.getByRole("button", { name, exact: true }).click();
      await expect(page.locator("tbody tr").first()).toBeVisible({
        timeout: 30_000,
      });
      await expect(
        page
          .locator(
            state.view === "bar" ? ".explored .bars li" : ".explored circle",
          )
          .first(),
      ).toBeVisible();
      expect(new URL(page.url()).search).toBe(write(state));
      await expect(page.getByText("Hindsight.")).toHaveCount(
        state.table === "hindsight" ? 1 : 0,
      );
      const wide = await page.evaluate(
        () => document.documentElement.scrollWidth,
      );
      expect(wide).toBeLessThanOrEqual(width);
    }
    expect(errors).toEqual([]);
  });

test("a shared link shows the same view, and Back returns to it", async ({
  page,
  context,
}) => {
  await page.goto("/explore");
  await page.getByRole("button", { name: "+ Filter" }).click();
  await page
    .getByRole("group", { name: "Filter 2" })
    .getByLabel("Column")
    .selectOption("team");
  await page
    .getByRole("group", { name: "Filter 2" })
    .getByLabel("Test")
    .selectOption("is");
  await page
    .getByRole("group", { name: "Filter 2" })
    .getByLabel("Value")
    .fill("NYK");
  await page.getByLabel("Color").selectOption("impact");
  await page.getByRole("button", { name: /^offense/ }).click();
  await expect(page.locator("tbody tr")).toHaveCount(2);
  const names = await cells(page, 2);
  const other = await context.newPage();
  await other.goto(page.url());
  await expect(other.locator("tbody tr")).toHaveCount(2);
  expect(await cells(other, 2)).toEqual(names);
  await expect(other.locator(".explored circle")).toHaveCount(2);
  await expect(other.getByLabel("Color")).toHaveValue("impact");
  const before = page.url();
  await page.getByRole("button", { name: "Young risers" }).click();
  await expect(page.locator(".explored .bars")).toBeVisible();
  await page.goBack();
  expect(page.url()).toBe(before);
  await expect(page.locator("tbody tr")).toHaveCount(2);
});

test("the builder and its SQL give the same rows", async ({
  page,
  request,
}) => {
  const outside = [];
  page.on(
    "request",
    (r) =>
      /^(blob|data):/.test(r.url()) ||
      new URL(r.url()).hostname === "127.0.0.1" ||
      outside.push(r.url()),
  );
  await page.goto(
    "/explore?table=players&view=table&filter=minutes:ge:300&filter=name:has:e&sort=defense:down",
  );
  await expect(page.locator("tbody tr").first()).toBeVisible();
  const built = await cells(page, 2);
  expect(built.length).toBeGreaterThan(2);
  await page.getByRole("button", { name: "Write SQL" }).click();
  await expect(page.locator("tbody tr")).toHaveCount(built.length, {
    timeout: 30_000,
  });
  expect(await cells(page, 2)).toEqual(built);
  // The result sorts like any other table, and keeps its own id column.
  await ask(
    page,
    "SELECT 40 + i AS id, 10 - i AS id, 'a' AS id_2 FROM range(3) t(i)",
  );
  expect(await page.locator("thead th").allTextContents()).toEqual([
    "id",
    "id 2",
    "id 2 2",
  ]);
  expect(await cells(page, 1)).toEqual(["40", "41", "42"]);
  await page.getByRole("button", { name: "id 2", exact: true }).click();
  await page.getByRole("button", { name: /^id 2 ↓/ }).click();
  expect(await cells(page, 2)).toEqual(["8", "9", "10"]);
  expect(await cells(page, 1)).toEqual(["42", "41", "40"]);
  await ask(page, 'SELECT i AS "score:total" FROM range(3) t(i)');
  await page.getByRole("button", { name: "score:total" }).click();
  expect(await cells(page, 1)).toEqual(["2", "1", "0"]);
  await page.reload();
  await expect(page.locator("tbody tr")).toHaveCount(3, { timeout: 30_000 });
  expect(await cells(page, 1)).toEqual(["2", "1", "0"]);
  // Every table arrives whole, with the columns that the copied text names.
  const { tables } = await (await request.get("/api/explore")).json();
  for (const t of tables) {
    await ask(page, `SELECT * FROM ${t.name} LIMIT 3`);
    await expect(page.locator("tbody tr")).toHaveCount(Math.min(3, t.rows));
    expect(await page.locator("thead th").allTextContents()).toEqual(
      t.columns.map((c) => c.name.replaceAll("_", " ")),
    );
    await ask(page, `SELECT count(*) AS n FROM ${t.name}`);
    expect(await cells(page, 1)).toEqual([String(t.rows)]);
  }
  await ask(
    page,
    "SELECT max(day) AS last, 1::DECIMAL(6,2) / 4 AS part, [1, 2] AS list, NULL AS nothing FROM history",
  );
  expect(await page.locator("tbody td").allTextContents()).toEqual([
    "2026-12-21",
    "0.25",
    "[1,2]",
    "—",
  ]);
  expect(outside).toEqual([]);
});

test("SQL is read-only, single and bounded, and says what went wrong", async ({
  page,
}) => {
  await page.goto("/explore?sql=SELECT+name+FROM+players&view=table");
  await expect(page.locator("tbody tr")).toHaveCount(12, { timeout: 30_000 });
  const alert = page.getByRole("alert");
  for (const [sql, said] of [
    ["SELECT nme FROM players", /nme/],
    ["DELETE FROM players", /SELECT or WITH/],
    ["COMMIT", /SELECT or WITH/],
    ["/* hi */ INSTALL httpfs", /SELECT or WITH/],
    ["WITH a AS (SELECT 1) DELETE FROM players", /read-only/i],
    ["SELECT 1; DROP TABLE players", /multiple|single/i],
    ["SELECT * FROM read_csv('https://example.com/a.csv')", /disabled/],
    ["SELECT * FROM 'players.csv'", /disabled/],
  ]) {
    await ask(page, sql);
    await expect(alert).toContainText(said);
  }
  await ask(page, "-- count\nSELECT 1 AS a");
  await expect(page.locator("tbody tr")).toHaveCount(1);
  await ask(page, "SELECT count(*) AS n FROM players;");
  expect(await cells(page, 1)).toEqual(["12"]);
  for (const sql of [
    "SELECT * FROM query_table('hind' || 'sight')",
    "SUMMARIZE hindsight",
  ]) {
    await ask(page, sql);
    await expect(page.locator("tbody tr").first()).toBeVisible();
    await expect(page.getByText("Hindsight.")).toBeVisible();
  }
  await ask(page, "SELECT i FROM range(20000) t(i)");
  await expect(page.getByText("Only the first 5,000 rows")).toBeVisible();
  await ask(page, "SELECT count(*) AS n FROM teams");
  await expect(page.locator("tbody tr")).toHaveCount(1);
});

test("the text for an AI holds the current schema", async ({
  page,
  context,
  request,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/explore");
  await page.getByRole("button", { name: "Copy schema for your AI" }).click();
  await expect(page.getByText("Copied")).toBeVisible();
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  const { tables } = await (await request.get("/api/explore")).json();
  const edition = await (await request.get("/api/edition")).json();
  expect(copied).toBe(schemaText(tables, edition));
  expect(copied).toContain(edition.day);
  for (const t of tables) {
    expect(copied).toContain(`CREATE TABLE ${t.name} (`);
    for (const c of t.columns) expect(copied).toContain(`  ${c.name} `);
  }
  expect(sqlOf(PRESETS[0].state, tables[0].columns)).toContain(
    "WHERE minutes >= 300",
  );
});

test("a runaway query and a table that never arrives both end, and the next query works", async ({
  page,
}) => {
  await page.clock.install();
  let held = true;
  await page.route("**/api/explore/history*", (route) =>
    held ? null : route.continue(),
  );
  await page.goto("/explore?view=table&sql=SELECT+1+AS+a");
  await expect(page.getByText("Running…")).toBeVisible();
  await page.waitForTimeout(500);
  await page.clock.fastForward(31_000);
  await expect(page.getByRole("alert")).toContainText(
    "did not send this table",
  );
  held = false;
  await ask(page, "SELECT 2 AS a");
  expect(await cells(page, 1)).toEqual(["2"]);
  const endless =
    "SELECT sum(a.i * b.i) AS s FROM range(10000000) a(i), range(10000000) b(i)";
  await page.getByLabel(/^SQL/).fill(endless);
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText("Running…")).toBeVisible();
  await page.waitForTimeout(500);
  await page.clock.fastForward(16_000);
  await expect(page.getByRole("alert")).toContainText(
    "Stopped after 15 seconds",
  );
  await ask(page, "SELECT 3 AS a");
  expect(await cells(page, 1)).toEqual(["3"]);
});
