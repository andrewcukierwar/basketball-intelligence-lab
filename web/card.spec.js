import fs from "node:fs";
import { expect, test } from "@playwright/test";
import { card, citation, fileName, footer, KINDS, receipt } from "./card.js";

const edition = {
  id: "20261223T000000Z",
  day: "2026-12-23",
  as_of: "2026-12-23T15:23:00+00:00",
  model: "JALEN",
  version: "21b607e8",
  label: "Experimental",
  synthetic: false,
  signed: { at: "2026-12-23T16:00:00+00:00", by: "FreeTSA" },
  manifest_sha256: "ab12",
  sources: "NBA.com",
};

test("the footer, citation and receipt name the edition and what the numbers are", () => {
  const about = {
    title: "Jokić’s “rating”",
    kind: "hindsight",
    range: "95% range",
    made: "REPLAY: made later.",
    path: "/x",
    data: [1],
  };
  const under = footer(edition, about).join("\n");
  for (const part of [
    "December 23, 2026 edition, 20261223T000000Z",
    "version 21b607e8",
    "10:23 AM ET",
    "Timestamped by FreeTSA",
    "REPLAY",
    "95% range",
    "Experimental",
  ])
    expect(under).toContain(part);
  const cited = citation(edition, about);
  expect(cited).toContain("HINDSIGHT ONLY");
  expect(cited).toContain("SHA-256 ab12");
  expect(cited).not.toContain("INVENTED");
  expect(citation({ ...edition, synthetic: true }, about)).toMatch(/^INVENTED/);
  expect(receipt(edition, about)).toMatchObject({
    kind: "HINDSIGHT ONLY: What happened. Not a rating, not a forecast",
    edition: { id: edition.id, manifest_sha256: "ab12", files_sha256: null },
    data: [1],
  });
  expect(fileName(about.title, edition)).toBe(
    "bill-jokics-rating-20261223T000000Z",
  );
  expect(typeof card).toBe("function");
});

async function saved(page, held, type) {
  if (!(await held.evaluate((d) => d.open)))
    await held.locator("summary").click();
  const [file] = await Promise.all([
    page.waitForEvent("download"),
    held.getByRole("button", { name: type }).click(),
  ]);
  const data = fs.readFileSync(await file.path());
  return { name: file.suggestedFilename(), data };
}

const CARDS = {
  "/": ["estimate"],
  "/players/0": ["estimate", "estimate", "estimate", "hindsight"],
  "/forecasts/0022600500": ["estimate"],
  "/track-record": ["record", "record", "record"],
  "/research/styles": ["style", "history"],
  "/explore": ["explore"],
};

for (const [address, kinds] of Object.entries(CARDS))
  test(`cards of ${address}`, async ({ page, request }) => {
    const about = await (await request.get("/api/edition")).json();
    const outside = [];
    await page.goto(address);
    const all = page.locator("details.save");
    await expect(all).toHaveCount(kinds.length);
    await page.waitForLoadState("networkidle"); // the page's own requests are done
    page.on(
      "request",
      (r) =>
        /^(blob|data):/.test(r.url()) ||
        r.url().includes(".woff2") ||
        outside.push(r.url()),
    );
    for (const [i, kind] of kinds.entries()) {
      const { name, data } = await saved(page, all.nth(i), "SVG");
      expect(name).toMatch(/^bill-[a-z0-9-]+-invented\.svg$/);
      const svg = data.toString();
      const parsed = await page.evaluate((text) => {
        const doc = new DOMParser().parseFromString(text, "image/svg+xml");
        return {
          broken: !!doc.querySelector("parsererror, foreignObject, image"),
          receipt: doc.querySelector("metadata").textContent,
          marks: doc.querySelectorAll(".watermark").length,
          text: [...doc.querySelectorAll("text")]
            .map((t) => t.textContent)
            .join("\n"),
        };
      }, svg);
      expect(parsed.broken).toBe(false);
      expect(parsed.marks).toBeGreaterThan(1);
      expect(parsed.text).toContain("INVENTED TEST DATA");
      expect(parsed.text).toContain(KINDS[kind][0]);
      expect(parsed.text).toContain(KINDS[kind][1]);
      expect(parsed.text).toContain(`version ${about.version}`);
      expect(parsed.text).not.toContain("Save or cite");
      expect(parsed.text).not.toMatch(/undefined|NaN/);
      const held = JSON.parse(parsed.receipt);
      expect(held.edition).toMatchObject({ day: about.day, synthetic: true });
      expect(held.page).toContain(address);
      expect(held.data).toBeTruthy();
      expect(svg).toContain("@font-face");
      expect(svg).not.toMatch(/(href|src)="http|var\(--/);
    }
    const { data } = await saved(page, all.first(), "PNG");
    expect(data.subarray(1, 4).toString()).toBe("PNG");
    expect(data.readUInt32BE(16)).toBeGreaterThan(900); // twice the size on screen
    expect(outside).toEqual([]);
  });

test("a game card says whether it was made before tip-off", async ({
  page,
}) => {
  await page.route("**/api/games/0022600500*", async (route) => {
    const answer = await route.fetch();
    await route.fulfill({
      response: answer,
      json: { ...(await answer.json()), made: "after" },
    });
  });
  await page.goto("/forecasts/0022600500");
  const { data } = await saved(page, page.locator("details.save"), "SVG");
  expect(data.toString()).toContain("REPLAY: made after tip-off");
});

test("citation and receipt can be copied", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/players/0");
  const held = page.locator("details.save").last();
  await held.locator("summary").click();
  await held.getByRole("button", { name: "Copy citation" }).click();
  const read = () => page.evaluate(() => navigator.clipboard.readText());
  await expect.poll(read).toMatch(/^INVENTED TEST DATA.*HINDSIGHT ONLY/);
  await held.getByRole("button", { name: "Copy receipt" }).click();
  await expect.poll(read).toContain('"synthetic": true');
  expect(JSON.parse(await read()).data.credit.games).toBe(2);
});

test("a query that may mix hindsight and estimates makes no card", async ({
  page,
}) => {
  await page.goto(
    "/explore?view=scatter&x=a&y=b&sql=" +
      encodeURIComponent(
        "SELECT p.war AS a, h.war_so_far AS b FROM players p JOIN hindsight h USING (player_id)",
      ),
  );
  await expect(page.locator(".explored svg")).toBeVisible({ timeout: 30_000 });
  await expect(page.locator("details.save")).toHaveCount(0);
});

const receiptOf = ({ data }) =>
  JSON.parse(
    data
      .toString()
      .match(/<metadata>(.*)<\/metadata>/)[1]
      .replaceAll("&quot;", '"')
      .replaceAll("&lt;", "<")
      .replaceAll("&gt;", ">")
      .replaceAll("&amp;", "&"),
  );

test("an Explore card holds what is drawn, with its color scale", async ({
  page,
}) => {
  const sql =
    "SELECT CASE WHEN i > 9 THEN i END AS x, i * 2 AS y, i AS c, '<b> & \"' || i AS name FROM range(1010) t(i)";
  const link = (view) =>
    page.goto(
      `/explore?view=${view}&x=x&y=y&color=c&sql=${encodeURIComponent(sql)}`,
    );
  await link("scatter");
  await expect(page.locator(".explored svg.plot")).toBeVisible({
    timeout: 30_000,
  });
  const card = await saved(page, page.locator("details.save"), "SVG");
  const found = receiptOf(card);
  expect(found.data.sql).toBe(sql);
  expect(found.data.rows).toBe(1010);
  expect(found.data.drawn).toHaveLength(1000);
  expect(found.data.drawn[0]).toEqual({
    name: '<b> & "10',
    x: 10,
    y: 20,
    c: 10,
  });
  const drawn = await page.evaluate((text) => {
    const doc = new DOMParser().parseFromString(text, "image/svg+xml");
    return {
      broken: !!doc.querySelector("parsererror"),
      dots: doc.querySelectorAll("circle").length,
      stops: [...doc.querySelectorAll("stop")].map((s) =>
        s.getAttribute("stop-color"),
      ),
      fill: doc.querySelector("linearGradient + rect").getAttribute("fill"),
    };
  }, card.data.toString());
  expect(drawn.broken).toBe(false);
  expect(drawn.dots).toBeGreaterThanOrEqual(1000);
  expect(new Set(drawn.stops).size).toBeGreaterThan(1);
  expect(drawn.fill).toContain("#shades");
  await link("bar");
  await expect(page.locator(".bars li")).toHaveCount(30, { timeout: 30_000 });
  const bars = receiptOf(
    await saved(page, page.locator("details.save"), "SVG"),
  );
  expect(bars.data.drawn).toHaveLength(30);
  expect(bars.data.drawn[0]).toEqual({ name: '<b> & "0', y: 0 });
});

test("cards say what a color, a range and a projection mean", async ({
  page,
}) => {
  await page.goto("/research/styles");
  await page.getByLabel("Color by").selectOption("net");
  const map = await saved(page, page.locator("details.save").first(), "SVG");
  expect(map.data.toString()).toContain("Rating, points per 100");
  expect(map.data.toString()).toContain("The colors are JALEN’s ratings");
  expect(receiptOf(map).data[0]).toHaveProperty("net");
  await page.getByLabel("Season").selectOption("2010");
  const old = await saved(page, page.locator("details.save").first(), "SVG");
  expect(old.data.toString()).toContain(">no rating</text>");
  expect(receiptOf(old).uncertainty).toContain(
    "None of the players shown has a rating",
  );
  expect(receiptOf(old).uncertainty).not.toContain("The colors");
  await page.goto("/");
  const plot = await saved(page, page.locator("details.save").first(), "SVG");
  expect(plot.data.toString()).toMatch(/>\s*Starting projection\s*<\/text>/);
  expect(plot.data.toString()).not.toContain("Preseason");
  expect(receiptOf(plot).uncertainty).toContain("for 1 of them from before");
  expect(receiptOf(plot).data.map((p) => p.projected_before)).toContain(
    "2026-11-02",
  );
  await page.goto("/forecasts/0022600500");
  const game = receiptOf(
    await saved(page, page.locator("details.save"), "SVG"),
  );
  expect(game.uncertainty).toMatch(/80% range of the margin.*80% range of the/);
  expect(game.uncertainty).toContain("Each holds on its own");
});

test("a card saved while the page still moves is not caught halfway", async ({
  page,
}) => {
  await page.goto("/");
  await page.addStyleTag({
    content: ".label { animation-delay: 60s !important }",
  });
  const plot = await saved(page, page.locator("details.save").first(), "SVG");
  const faded = plot.data.toString().match(/<g[^>]* opacity="0[^"]*"/g);
  expect(faded).toBeNull();
});
