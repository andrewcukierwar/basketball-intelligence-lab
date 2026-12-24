import { test, expect } from "@playwright/test";

for (const width of [390, 1280])
  test(`linked edition at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/");
    await expect(page.getByRole("note")).toContainText("invented");
    await page.locator('circle[aria-label="Miles Wells"]').click();
    await expect(page.locator("aside")).toContainText("Miles Wells");
    await expect(page.locator(".selected")).toContainText("Miles Wells");
    await expect(page.locator(".selected .spark")).toHaveCSS(
      "color",
      "rgb(232, 105, 11)",
    );
    await page.locator("tbody").getByText("Kai Reid").click();
    await expect(page.locator("circle[aria-pressed=true]")).toHaveAttribute(
      "aria-label",
      "Kai Reid",
    );
    await expect(page.locator("aside")).toContainText("Kai Reid");
    await page.getByRole("button", { name: "Defense" }).click();
    await expect(page.locator("tbody tr").first()).toContainText("Leon West");
    await page.getByRole("searchbox").fill("nyk");
    await expect(page.locator("tbody tr")).toHaveCount(2);
    await expect(page.locator(".plot circle")).toHaveCount(2);
    for (const selector of ["header", "nav", ".plot", ".scroll"]) {
      const box = await page.locator(selector).boundingBox();
      expect(box.width).toBeGreaterThan(280);
      expect(box.x + box.width).toBeLessThanOrEqual(width);
    }
    await page.getByRole("searchbox").fill("Ellis Cole");
    const labels = await page
      .locator(".plot text[text-anchor=end]:not(.zone)")
      .allTextContents();
    expect(labels.length).toBeGreaterThan(4);
    expect(new Set(labels).size).toBe(labels.length);
    await noOverflow(page, width);
    await page.getByRole("searchbox").fill("nobody");
    await page.getByRole("button", { name: "Show everyone" }).click();
    await expect(page.locator("tbody tr")).toHaveCount(12);
  });

for (const width of [390, 1280])
  test(`profile at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/players/0");
    for (const heading of [
      "The four factors",
      "What the rating is made of",
      "Skills this season",
      "Player type: Lead guard",
      "Play types last season",
      "Whom this player guards",
      "What actually happened",
    ])
      await expect(page.getByRole("heading", { name: heading })).toBeVisible();
    const [offense, defense] = ["offense", "defense"].map((side) =>
      page.getByLabel(`Parts of the ${side} rating`),
    );
    await expect(
      page.getByLabel("Four factors of the defense rating"),
    ).toContainText("Forcing turnovers");
    await expect(offense).toContainText("Three-point shooting");
    await expect(offense).not.toContainText("Role and playing time");
    await expect(defense).toContainText("Role and playing time");
    await expect(defense).not.toContainText("Three-point shooting");
    await expect(page.locator(".hindsight")).toContainText("not a forecast");
    await expect(page.locator(".hindsight .tiles")).toContainText("WAR so far");
    const ahead = page.locator(".tiles").first();
    await expect(ahead).toContainText("Projected WAR");
    await expect(ahead).not.toContainText("so far");
    await page.getByText("Game by game").click();
    await expect(page.locator("details tbody tr").first()).toContainText(
      "Dec 19 at DEN",
    );
    await expect(page.getByText("Unrated player")).toBeVisible();
    await noOverflow(page, width);
  });

test("profile of a player with few minutes", async ({ page }) => {
  await page.goto("/players/4");
  await expect(page.locator("main")).toContainText("Too few minutes so far");
  await expect(page.locator(".hindsight")).toHaveCount(0);
});

for (const width of [390, 1280])
  test(`teams at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/teams");
    await expect(page.locator("tbody tr").first()).toContainText("New York");
    await page.getByRole("button", { name: "Margin" }).click();
    await page.getByRole("button", { name: "Margin" }).click();
    await expect(page.locator("tbody tr").first()).toContainText("Boston");
    await noOverflow(page, width);
    await page.getByRole("link", { name: "New York" }).click();
    await expect(page.locator("h1")).toHaveText("New York");
    await expect(page.locator("main")).toContainText("Most used lineups");
    await noOverflow(page, width);
    await page.goto("/teams/BOS");
    await expect(page.locator("main")).toContainText("No five has played");
  });

for (const width of [390, 1280])
  test(`forecasts and what-if at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/forecasts");
    await expect(page.locator("article")).toHaveCount(2);
    await expect(page.locator("article").nth(1)).toContainText(
      "OKC had not reported",
    );
    await noOverflow(page, width);
    await page.getByRole("link", { name: "BOS at NYK" }).click();
    const answer = page.locator(".answer");
    await expect(answer).toContainText("NYK by");
    await expect(answer).not.toContainText("was");
    await page.getByLabel("Status of Ash North").selectOption("out");
    await expect(answer).toContainText("was NYK by");
    await page.getByLabel("Minute limit of Bo North").fill("20");
    await expect(
      page.locator("tr", { hasText: "Bo North" }).first(),
    ).toContainText("20.0");
    for (const who of ["Cy", "Dee", "Eli", "Fox"])
      await page.getByLabel(`Status of ${who} North`).selectOption("out");
    await expect(page.getByRole("alert")).toContainText("fewer than five");
    await page.getByRole("button", { name: "Undo all" }).click();
    await expect(answer).not.toContainText("was");
    await noOverflow(page, width);
  });

for (const width of [390, 1280])
  test(`fantasy at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/research");
    await page.getByRole("link", { name: "Fantasy" }).click();
    await expect(page.locator("article")).toContainText("Sam Lane (28 min)");
    const first = page.locator("tbody").last().locator("tr").first();
    const before = await first.innerText();
    for (const name of ["Points", "Steals", "FG%"])
      await page.getByLabel(name, { exact: true }).selectOption("0");
    await expect(first).not.toHaveText(before);
    await page.getByLabel("Stats for").selectOption("today");
    const some = await page.locator("tbody").last().locator("tr").count();
    await page.getByLabel("Stats for").selectOption("season");
    expect(
      await page.locator("tbody").last().locator("tr").count(),
    ).toBeGreaterThan(some);
    await page.getByLabel("League").selectOption("points");
    for (const name of [
      "Rebounds",
      "Assists",
      "Threes",
      "Steals",
      "Blocks",
      "Turnovers",
    ])
      await page.getByLabel(name, { exact: true }).fill("0");
    // Only points count, so the value column equals the points column.
    const cells = await first.locator("td, th").allInnerTexts();
    expect(Number(cells[3])).toBeCloseTo(Number(cells[6]), -1);
    await noOverflow(page, width);
  });

for (const width of [390, 1280])
  test(`player chances at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/research");
    await page.getByRole("link", { name: "Player chances" }).click();
    const answer = page.locator(".answer");
    await expect(answer).toContainText("chance that all of these happen");
    await page.getByLabel("Number").first().fill("200");
    await expect(page.getByRole("alert")).toContainText("almost impossible");
    await page.getByLabel("Remove").first().click();
    await expect(answer).not.toContainText("all of these");
    await expect(answer).toContainText("%");
    await page.getByRole("button", { name: "Add another" }).click();
    await page.getByLabel("Who").nth(1).selectOption("total");
    await expect(answer).toContainText("all of these");
    const good = page.locator("tbody").last().locator("td").nth(3);
    const two = Number(await good.textContent());
    await page.getByLabel("Fantasy player 3").selectOption({ index: 1 });
    await expect
      .poll(async () => Number(await good.textContent()))
      .toBeGreaterThan(two);
    await page.getByLabel("Game").selectOption({ index: 1 });
    await expect(answer).toContainText("chance that all");
    await noOverflow(page, width);
  });

test("fantasy values follow their definition", async () => {
  const { line, nineCategory, pointsLeague } = await import("./fantasy.js");
  const rates = (pts, fgm, ftm) => ({
    ...{ pts, reb: 5, ast: 5, fg3m: 1, stl: 1, blk: 1, tov: 2 },
    ...{ fgm, fga: 10, ftm, fta: 4 },
  });
  const p = (id, r) => ({
    id,
    minutes: 36,
    share: 0.5,
    left: 40,
    week: 4,
    rates: r,
  });
  const people = [
    p(1, rates(20, 6, 3)),
    p(2, rates(10, 4, 3)),
    p(3, rates(30, 5, 3)),
  ];
  const rows = people.map((q) => ({ id: q.id, ...line(q, "season") }));
  expect(rows[0].games).toBe(20);
  expect(rows[0].pts).toBe(400);
  expect(line(people[0], "week").pts).toBe(40);
  expect(line({ ...people[0], left: 0 }, "season")).toBeNull();
  // Today's forecast replaces the usual chance of playing for that one game.
  const now = { active: 0.8, minutes: 18, pts: 9, reb: 1, ast: 1 };
  const busy = {
    ...people[0],
    today: { ...now, fg3m: 0, stl: 0, blk: 0, tov: 1 },
  };
  expect(line(busy, "week")).toMatchObject({ games: 2.8, pts: 49, fgm: 15 });
  expect(line(busy, "today")).toMatchObject({
    games: 0.8,
    minutes: 18,
    pts: 9,
  });
  expect(line(people[0], "today")).toBeNull();
  const nine = nineCategory(rows, 3);
  const z = Object.fromEntries(nine.map((r) => [r.id, r.z]));
  expect(z[3].pts).toBeCloseTo(Math.sqrt(1.5), 9);
  expect(z[1].fg).toBeCloseTo(Math.sqrt(1.5), 9); // one make above average, by volume
  expect(z[2].ft).toBeCloseTo(0, 9);
  expect([1, 3]).toContain(nine[0].id); // equal: one leads each
  expect(nineCategory(rows, 3, { pts: 0 })[0].id).toBe(1);
  expect(pointsLeague(rows, { pts: 1, tov: -1 })[0].value).toBe(560);
});

for (const width of [390, 1280])
  test(`season outlook at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/research");
    await page.getByRole("link", { name: "Season outlook" }).click();
    const rows = page.locator("tbody tr");
    await expect(rows).toHaveCount(3);
    await expect(rows.first()).toContainText("20–8");
    await expect(rows.first()).toContainText("50–62");
    await page.getByRole("button", { name: "West" }).click();
    await expect(rows).toHaveCount(1);
    await expect(page.locator("h2").first()).toHaveText(
      "Los Angeles Lakers, 10–18",
    );
    await expect(page.getByText("First pick: 10%")).toBeVisible();
    await expect(page.locator(".race").first()).toContainText("65% chance");
    await noOverflow(page, width);
  });

for (const width of [390, 1280])
  test(`trades, contracts and rest at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/research");
    await page.getByRole("link", { name: "Trades, contracts" }).click();
    const tables = page.locator("table");
    await expect(tables.first().locator("tbody tr")).toHaveCount(2);
    await page.getByLabel("New team").first().selectOption("");
    await page.getByRole("button", { name: "Remove" }).last().click();
    await expect(tables.first().locator("tbody tr")).toHaveCount(1);
    await expect(page.getByText("There is no salary data here")).toBeVisible();
    await page.getByRole("button", { name: "Drop a year" }).click();
    await expect(page.getByText("over 2 seasons")).toBeVisible();
    await page.getByLabel("Growth").fill("");
    await expect(page.getByLabel("Growth")).toBeFocused();
    await page.getByLabel("Growth").fill("5");
    await page.getByLabel("Salary 2026–27").fill("99");
    await expect(page.getByText("first salary is above")).toBeVisible();
    await page.getByLabel("Player to rest").selectOption({ index: 0 });
    await expect(page.getByLabel("Salary 2026–27")).toHaveValue("99");
    await page.getByLabel("Player to rest").selectOption({ index: 1 });
    await page.getByRole("button", { name: "Sign a free agent" }).click();
    await page.getByLabel("Signing team").selectOption("BOS");
    await expect(tables.first().locator("tbody tr")).toHaveCount(2);
    await page.getByLabel("Games off").fill("1");
    await expect(page.getByText("Resting 1 game costs")).toBeVisible();
    await page.getByRole("button", { name: "Show the whole schedule" }).click();
    await expect(page.getByText("second night")).toBeVisible();
    await page.getByRole("button", { name: "Show all 30" }).click();
    await expect(tables.last().locator("tbody tr")).toHaveCount(30);
    await noOverflow(page, width);
  });

test("real salaries fill in the contract and are not judged as new", async ({
  page,
}) => {
  let other;
  await page.route("**/api/roster", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    data.salaries = "a test file";
    data.payrolls = Object.fromEntries(data.teams.map((t) => [t, 180.125]));
    data.players[0].pay = [16.868, 44];
    other = String(data.players[1].id);
    await route.fulfill({ response, json: data });
  });
  await page.goto("/research/roster");
  await expect(page.getByLabel("Other salaries")).toHaveValue("163.257");
  await expect(page.getByText("Salaries: a test file").last()).toBeVisible();
  await expect(page.getByText("over 2 seasons")).toBeVisible();
  await expect(page.getByText("Raises above 8%")).toHaveCount(0);
  await page.getByLabel("Salary 2027–28").fill("45");
  await expect(page.getByText("Raises above 8%")).toBeVisible();
  await page.getByLabel("Player under contract").selectOption(other);
  await expect(page.getByLabel("Other salaries")).toHaveValue("180.125");
  await expect(page.getByText("No salary is listed for")).toBeVisible();
});

for (const width of [390, 1280])
  test(`during the game at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/research");
    await page.getByRole("link", { name: "During the game" }).click();
    // The made-up feed stopped long ago, and the page must say so.
    await expect(page.getByRole("status")).toContainText("Out of date");
    await expect(page.locator("article")).toContainText("Q3 1:36");
    await expect(page.locator("article")).toContainText("NYK ball");
    await expect(page.locator("article .chart")).toBeVisible();
    await expect(page.locator("h3").last()).toContainText("DEN");
    await page.getByRole("button", { name: "Dec 19" }).click();
    await expect(page.locator("h3").last()).toContainText("OKC");
    await page.getByLabel("Team").selectOption("DEN");
    await expect(page.locator("h3").last()).toContainText("DEN");
    const caption = page.locator("figcaption").last();
    await expect(caption).toContainText("DEN");
    await page.locator(".chart").last().hover();
    await expect(caption).toContainText("Expected");
    await expect(page.getByText("2 of 3 finished games")).toBeVisible();
    await noOverflow(page, width);
  });

test("a live page that loses its server keeps the old numbers and says so", async ({
  page,
}) => {
  await page.clock.install();
  await page.goto("/research/live");
  await expect(page.getByRole("status")).toBeVisible();
  await page.route("**/api/inplay*", (route) => route.abort());
  await page.clock.runFor(11_000);
  await expect(page.getByRole("alert")).toContainText("may be old");
  await expect(page.getByRole("status")).toContainText("cannot reach");
  await page.unroute("**/api/inplay*");
  await page.route("**/api/inplay*", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: "{" }),
  );
  await page.clock.runFor(11_000);
  await expect(page.getByRole("alert")).toContainText("half an answer");
  await expect(page.locator("article")).toContainText("Q3 1:36");
});

test("a page opened before tip-off finds the game, then loses its feed", async ({
  page,
}) => {
  await page.clock.install();
  let change = (g) => ({ ...g, now: null });
  await page.route("**/api/inplay*", async (route) => {
    const response = await route.fetch(),
      body = await response.json();
    body.watching = true;
    body.games = body.games.map(change);
    await route.fulfill({ json: body });
  });
  await page.goto("/research/live");
  await expect(page.getByText("appear here when they start")).toBeVisible();
  await expect(page.getByRole("status")).toHaveCount(0);
  const becomes = (status, more) => (g) =>
    g.now ? { ...g, now: { ...g.now, status, ...more } } : g;
  change = becomes("live");
  await page.clock.runFor(61_000);
  await expect(page.getByRole("status")).toHaveText("Live");
  // A correction takes away the point under the pointer.
  await page.locator("article .chart").hover({ position: { x: 300, y: 60 } });
  change = (g) =>
    g.now
      ? {
          ...g,
          now: { ...g.now, status: "live", points: g.now.points.slice(0, 5) },
        }
      : g;
  await page.clock.runFor(11_000);
  await expect(page.locator("article figcaption")).toContainText("Q1");
  change = becomes("quiet", { quiet: 420 });
  await page.clock.runFor(11_000);
  await expect(page.getByRole("status")).toContainText("No new play for 7 min");
  change = becomes("held", { left: 0, points: [] });
  await page.clock.runFor(11_000);
  await expect(page.getByRole("status")).toContainText("does not add up");
  await expect(page.locator("article")).toContainText("End of Q3");
  await expect(page.locator("article .chart")).toHaveCount(0);
  change = (g) => ({ ...g, now: null, unread: "ValueError" });
  await page.clock.runFor(11_000);
  await expect(page.getByText("cannot be read").first()).toBeVisible();
});

test("players sort by WAR, which the trade page counts the same way", async ({
  page,
  request,
}) => {
  const { players } = await (await request.get("/api/roster")).json();
  const text = (p) => {
    const n = p.worth[0].wins;
    return (n < 0 ? "−" : "+") + Math.abs(n).toFixed(1);
  };
  const shown = players
    .filter((p) => p.name !== "Jules Price") // no playing time expected
    .sort((a, b) => b.worth[0].wins - a.worth[0].wins)
    .map(text);
  const cells = page.locator("tbody tr td:nth-child(10)");
  await page.goto("/");
  await page.getByLabel("Minutes played").selectOption("0");
  await page.getByRole("button", { name: /^WAR/ }).click();
  await expect(cells).toHaveText([...shown, "—"]);
  // not the order of the ratings
  const ranks = await page.locator("tbody tr td:first-child").allTextContents();
  expect(ranks).not.toEqual([...ranks].sort((a, b) => a - b));
  await page.getByRole("button", { name: /^WAR/ }).click();
  await expect(cells).toHaveText([...shown.reverse(), "—"]);
});

test("the masthead finds players and teams from any page", async ({ page }) => {
  await page.goto("/teams");
  const open = page.getByRole("button", { name: "Search" });
  await open.click();
  const box = page.getByLabel("Find a player or team");
  await expect(box).toBeFocused();
  await box.fill("new york");
  await expect(page.locator(".search a")).toHaveText(["New York"]);
  await box.fill("nobody at all");
  await expect(page.locator(".search")).toContainText("Nobody by that name");
  await box.press("Escape");
  await expect(box).toHaveCount(0);
  await expect(open).toBeFocused();
  await open.click();
  await box.fill("miles w");
  await expect(page.locator(".search a")).toHaveText(["Miles Wells"]);
  await box.press("Enter");
  await expect(page.locator("h1")).toHaveText("Miles Wells");
});

test("a position leaves the same players in the chart and the table", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.locator("tbody tr").first()).toBeVisible();
  const all = await page.locator("tbody tr").count();
  await page.getByLabel("Position").selectOption("G");
  const some = await page.locator("tbody tr").count();
  expect(some).toBeGreaterThan(0);
  expect(some).toBeLessThan(all);
  await expect(page.locator(".who")).toContainText(/guard/i);
});

// A player without a preseason rating stays in the table but has no dot.
test("missing projection", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Minutes played").selectOption("0");
  await page.getByRole("searchbox").fill("Sam Lane");
  await expect(page.locator(".plot")).toHaveCount(0);
  await expect(page.locator("aside")).toContainText("No projection");
  await page.getByText("View profile").click();
  await expect(page.locator("h1")).toHaveText("Sam Lane");
  await expect(page.locator(".card figcaption")).toContainText("Dec 21");
});

for (const width of [390, 1280])
  test(`track record at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/track-record");
    await expect(page.locator(".disclosure")).toContainText(
      "None of these forecasts were saved before tip-off",
    );
    const scores = page.locator("tbody").first();
    const log = page.locator("tbody").last().locator("tr");
    await expect(scores.locator("tr")).toHaveCount(5);
    await expect(scores).toContainText("Closing line");
    await expect(scores).toContainText("BIL-Joint");
    await expect(log).toHaveCount(3);
    for (const [period, games, inLog] of [
      ["month", 34, 2],
      ["week", 22, 1],
    ]) {
      await page
        .getByLabel("Games", { exact: false })
        .and(page.locator("select"))
        .selectOption(period);
      await expect(page.getByText(`${games} games, `).first()).toBeVisible();
      await expect(scores).toContainText(`${games / 2}–${games / 2}`);
      await expect(log).toHaveCount(inLog);
      await noOverflow(page, width);
    }
    await expect(page.getByText("0.30 points larger")).toBeVisible();
    await expect(page.getByText("news up to the tip-off itself")).toBeVisible();
    await page.getByLabel("Measure").selectOption("log_loss");
    await expect(page.locator("figcaption")).toContainText("JALEN 0.61");
    await noOverflow(page, width);
    await page.getByRole("link", { name: "against other public" }).click();
    const rows = page.locator("tbody").first().locator("tr");
    await expect(rows).toHaveCount(4);
    const margins = page.locator("tbody").nth(1);
    await expect(margins.locator("tr")).toHaveCount(5);
    await expect(margins.locator("i", { hasText: "T−30" })).toBeVisible();
    await expect(margins.locator("i", { hasText: "Vegas" })).toBeVisible();
    await expect(page.getByText("known only after the game")).toBeVisible();
    await page
      .getByLabel("Games", { exact: false })
      .and(page.locator("select"))
      .selectOption("week");
    await expect(page.getByText("22 games")).toBeVisible();
    await expect(margins).toContainText("12.32");
    await expect(rows.nth(1)).toContainText("JALEN*"); // by net error
    await expect(page.getByText("not yet an official HIB")).toBeVisible();
    await expect(page.getByRole("link", { name: "CC BY 4.0" })).toBeVisible();
    await expect(page.locator(".disclosure").first()).toContainText(
      "not forecasts",
    );
    await noOverflow(page, width);
    await page.getByLabel("Ratings").selectOption("preseason");
    await expect(rows).toHaveCount(3);
    await expect(page.getByText("JALEN’s row is missing today")).toBeVisible();
  });

test("a game without a line leaves the scores and the list", async ({
  page,
  context,
}) => {
  await page.route("**/api/record*", async (route) => {
    const data = await (await route.fetch()).json();
    data.log[1].sealed = true;
    data.market.windows.season.unpriced = [data.log[1].game_id];
    data.market.windows.season.games = 2;
    data.market.windows.week.rows = [];
    await route.fulfill({ json: data });
  });
  await page.goto("/track-record");
  const log = page.locator("tbody").last();
  await expect(log.locator("tr")).toHaveCount(2);
  await expect(log).not.toContainText("Nov 25");
  // the only sealed game is the one left out
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.getByRole("button", { name: "Copy for AI" }).first().click();
  await expect
    .poll(() => page.evaluate(() => navigator.clipboard.readText()))
    .toContain("2 games, 0 forecast before tip-off");
  await page.getByLabel("Games ").first().selectOption("week");
  await expect(page.getByText("line is left out here")).toBeVisible();
  await expect(page.locator("tbody").first().locator("tr")).toHaveCount(4);
});

test("missing yardsticks leave the rest of the page alone", async ({
  page,
}) => {
  await page.route("**/api/record", async (route) => {
    const response = await route.fetch();
    const json = { ...(await response.json()), market: null };
    await route.fulfill({ response, json });
  });
  await page.route("**/api/impact", (r) =>
    r.fulfill({ json: { board: null } }),
  );
  await page.goto("/track-record");
  await expect(page.getByText("No comparison yet")).toBeVisible();
  await expect(page.getByText("line is not available")).toBeVisible();
  await expect(page.locator("tbody").first().locator("tr")).toHaveCount(4);
  await expect(page.getByText("Error so far")).toBeVisible();
  await page.goto("/research/ratings");
  await expect(page.getByText("No comparison yet")).toBeVisible();
});

test("an API failure is shown, not hidden", async ({ page }) => {
  await page.route("**/api/record", (r) =>
    r.fulfill({ status: 503, json: { detail: "No site data yet" } }),
  );
  await page.goto("/track-record");
  await expect(page.getByRole("alert")).toHaveText("No site data yet");
});

async function noOverflow(page, width) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    width,
  );
}

test("the table ranks by impact per game, or per 100 possessions", async ({
  page,
}) => {
  const { players } = await (await page.request.get("/api/players")).json();
  const game = (p) => (p.net * (p.minutes / p.games) * 2.09) / 100;
  const names = (f) =>
    [...players].sort((a, b) => f(b) - f(a)).map((p) => p.name);
  const shown = page.locator("tbody tr td:nth-child(2)");
  await page.goto("/");
  await page.getByLabel("Minutes played").selectOption("0");
  await expect(shown).toHaveText(names(game));
  await expect(
    page.getByRole("columnheader", { name: "Per 100" }),
  ).toBeVisible();
  await page.getByLabel("Count").selectOption("");
  await expect(shown).toHaveText(names((p) => p.net));
  await expect(page.locator("tbody tr td:first-child").first()).toHaveText("1");
  await expect(
    page.getByRole("columnheader", { name: "Per game" }),
  ).toBeVisible();
  // a chosen column stays sorted when the unit changes
  await page.getByRole("button", { name: /^Defense/ }).click();
  await page.getByLabel("Count").selectOption("_game");
  await expect(
    page.getByRole("columnheader", { name: /^Defense/ }),
  ).toHaveAttribute("aria-sort", "descending");
});
