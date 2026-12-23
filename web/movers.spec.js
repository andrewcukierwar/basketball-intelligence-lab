import fs from "node:fs";
import { expect, test } from "@playwright/test";

for (const width of [390, 1280])
  test(`movers at ${width}`, async ({ page, request }) => {
    const data = await (await request.get("/api/movers")).json();
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/research");
    await page.getByRole("link", { name: "Movers and surprises" }).click();
    const rows = (title) =>
      page.locator("section", { hasText: title }).locator("tbody tr");
    const moved = rows("Whose rating moved most");
    for (const days of ["14", "30"]) {
      const { up, down } = data.moves[days];
      expect(up.length + down.length).toBeGreaterThan(0);
      await page.getByRole("button", { name: `${days} days` }).click();
      await expect(moved).toHaveCount(up.length + down.length);
      await expect(moved.first().getByRole("link")).toHaveText(
        (up[0] ?? down[0]).name,
      );
    }
    const best = data.box.above[0];
    await expect(
      rows("Better or worse than the box score").first().getByRole("link"),
    ).toHaveAttribute("href", `/players/${best.id}`);
    // Tonight: the links lead to the game whose what-if tool gives the same number
    const top = data.swings.most[0];
    const tonight = rows("Who tonight’s games depend on").first();
    await expect(
      tonight.locator(`a[href="/forecasts/${top.game}"]`),
    ).toBeVisible();
    const ask = async (status) =>
      (
        await (
          await request.get(
            `/api/games/${top.game}/whatif?status=${top.id}:${status}`,
          )
        ).json()
      ).after.margin;
    const gap = (await ask("available")) - (await ask("out"));
    expect(Math.abs(gap)).toBeCloseTo(Math.abs(top.margin), 0);
    // Luck sits in the hindsight box and nowhere else
    const box = page.locator(".hindsight");
    await expect(box).toHaveCount(1);
    await expect(box).toContainText("not a rating or a forecast");
    await expect(box.locator("tbody tr")).toHaveCount(
      data.hindsight.lucky.length + data.hindsight.unlucky.length,
    );
    await expect(page.locator("th", { hasText: "luck" })).toHaveCount(
      await box.locator("th", { hasText: "luck" }).count(),
    );
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(width);
  });

test("a saved card keeps tables apart that the page cuts off", async ({
  page,
}) => {
  await page.setViewportSize({ width: 720, height: 844 });
  await page.goto("/research/movers");
  const section = page.locator("section", {
    hasText: "Whose rating moved most",
  });
  await page.addStyleTag({ content: ".halves td { min-width: 90px }" });
  await expect(section.locator(".scroll")).toHaveCount(2);
  const [left, right] = await section
    .locator(".scroll")
    .evaluateAll((all) =>
      all.map((el) => [el.scrollWidth > el.clientWidth, el.offsetTop]),
    );
  expect(left[0]).toBe(true);
  expect(left[1]).toBe(right[1]); // side by side on the page
  await section.locator("summary").click();
  const [file] = await Promise.all([
    page.waitForEvent("download"),
    section.getByRole("button", { name: "SVG" }).click(),
  ]);
  const svg = fs.readFileSync(await file.path(), "utf8");
  const heads = await page.evaluate(
    (text) =>
      [
        ...new DOMParser()
          .parseFromString(text, "image/svg+xml")
          .querySelectorAll("text"),
      ]
        .filter((t) => t.textContent === "Change")
        .map((t) => Number(t.getAttribute("y"))),
    svg,
  );
  expect(heads[1] - heads[0]).toBeGreaterThan(40); // one under the other
  await expect(page.locator(".stacked")).toHaveCount(0);
});

async function changed(page, change) {
  await page.route("**/api/movers*", async (route) => {
    const answer = await route.fetch();
    const data = await answer.json();
    change(data);
    await route.fulfill({ response: answer, json: data });
  });
  await page.goto("/research/movers");
}

test("movers before anyone counts, without games", async ({ page }) => {
  const nobody = { players: 0, up: [], down: [] };
  await changed(page, (data) => {
    data.swings = { games: 0, most: [], undecided: [] };
    data.moves = {
      14: { since: "2026-10-06", ...nobody },
      30: { since: "2026-09-20", ...nobody },
    };
    data.box = { above: [], below: [] };
    data.typical = null;
    data.hindsight = { lucky: [], unlucky: [], typical: null };
  });
  await expect(page.getByText("No games today.")).toBeVisible();
  await expect(page.getByText("had a rating on Oct 6")).toBeVisible();
  await page.getByRole("button", { name: "30 days" }).click();
  await expect(page.getByText("had a rating on Sep 20")).toBeVisible();
  await expect(page.getByText("Nobody.", { exact: true })).toHaveCount(4);
  for (const held of await page.locator("details.save").all()) {
    await held.locator("summary").click();
    const [file] = await Promise.all([
      page.waitForEvent("download"),
      held.getByRole("button", { name: "SVG" }).click(),
    ]);
    expect(fs.readFileSync(await file.path(), "utf8")).not.toMatch(
      /±null|undefined|±\s*\(/,
    );
  }
});

test("replays, unrated players and missing reports are named", async ({
  page,
}) => {
  await changed(page, ({ swings }) => {
    const [first, second] = swings.most;
    Object.assign(first, { profile: false, reported: false, status: "none" });
    Object.assign(second, { profile: true, reported: true, status: "none" });
    for (const r of swings.most) r.made = "before";
    swings.undecided = [
      { ...second, status: "questionable", made: "after", name: "Late Case" },
    ];
  });
  const section = page.locator("section", {
    hasText: "Who tonight’s games depend on",
  });
  await expect(section.getByRole("note")).toContainText("REPLAY");
  await expect(section).not.toContainText("Looking ahead");
  const rows = section.locator("tbody tr");
  await expect(rows.nth(0)).toContainText("No report yet");
  await expect(rows.nth(0).getByRole("link")).toHaveCount(1); // only the game
  await expect(rows.nth(1)).toContainText("Not listed");
  await expect(rows.nth(1).getByRole("link")).toHaveCount(2);
});

test("every player link on the page opens a profile", async ({
  page,
  request,
}) => {
  await page.goto("/research/movers");
  await expect(page.locator("tbody tr").first()).toBeVisible();
  const links = await page
    .locator('main a[href^="/players/"]')
    .evaluateAll((all) => all.map((a) => a.getAttribute("href")));
  expect(links.length).toBeGreaterThan(5);
  for (const link of new Set(links))
    expect((await request.get("/api" + link)).status()).toBe(200);
});
