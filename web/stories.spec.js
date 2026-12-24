import { expect, test } from "@playwright/test";
import { closest, lead, riser, title } from "./stories.js";
import { dots, petals } from "./emblem.js";

const DAY = "2026-12-23",
  NEXT = "2026-12-24";
const player = (name, net, projection, more = {}) => ({
  id: name,
  name,
  net,
  projection,
  net_sd: 1.3,
  spark: Array(30).fill(net),
  ...more,
});
const says = (...players) => lead(players, players, DAY).headline;

test("the lead says what the numbers say", () => {
  const a = (net, projection) => player("Ann Able", net, projection);
  const b = (net, projection) => player("Bea Best Jr.", net, projection);
  expect(says(a(9, 7), b(5, 5))).toBe(
    "Able was projected to be the best. So far, even better.",
  );
  expect(says(a(7.2, 7), b(5, 5))).toMatch(/so good\.$/);
  expect(says(a(6, 7), b(5, 5))).toBe(
    "Able is still the best, but short of the projection.",
  );
  expect(says(a(9, 7), b(5, 8))).toBe(
    "Best Jr. was projected to be the best. Able has been.",
  );
  expect(says(a(9, null), b(5, 8))).toMatch(/^Best Jr\. was projected/);
  expect(says(a(9, null), b(5, null))).toBe("Nobody rates higher than Able.");
  expect(says(a(9, 7.01), b(5, 7.04))).toBe("Nobody rates higher than Able.");
  expect(says(a(9.04, 7), b(8.96, 5))).toBe(
    "Nothing separates Able and Best Jr.",
  );
  expect(lead([], [], DAY)).toBeNull();
});

test("a new best player leads, and else the stories take turns", () => {
  const rose = player("Ann Able", 9, 7, { spark: Array(30).fill(4) });
  const fell = player("Bea Best", 6, 6, { spark: Array(30).fill(8) });
  expect(says(rose, fell)).toBe("Able has passed Best for the top spot.");
  const people = [player("Ann Able", 9, 8.8), player("Cy Climb", 4, -2)];
  const both = [DAY, NEXT].map((day) => lead(people, people, day).id);
  expect(both.sort()).toEqual(["Ann Able", "Cy Climb"]);
  // a gain within the doubt is no story
  const calm = [player("Ann Able", 9, 8.8), player("Cy Climb", 4, 2)];
  for (const day of [DAY, NEXT])
    expect(lead(calm, calm, day).id).toBe("Ann Able");
});

test("the smaller stories hold on every kind of day", () => {
  const game = (chance, made = "before") => ({
    home: "NYK",
    away: "BOS",
    chance,
    made,
  });
  expect(closest([])).toBeNull();
  expect(closest([game(0.502)]).headline).toBe("Celtics–Knicks is a coin flip");
  expect(closest([game(0.44)]).headline).toBe(
    "Celtics by a hair over the Knicks",
  );
  expect(closest([game(0.8)]).headline).toMatch(/as close as it gets$/);
  expect(closest([game(0.51, "after"), game(0.7)]).game.chance).toBe(0.7);
  expect(riser({ since: DAY, up: [] })).toBeNull();
  expect(riser({ since: DAY, up: [{ name: "A B", change: 0.04 }] })).toBeNull();
  const team = (id, chance) => ({ id, reached: [1, chance] });
  expect(title([team("NYK", 0)])).toBeNull();
  expect(title([team("NYK", 0.3), team("BOS", 0.1)]).headline).toBe(
    "The Knicks are title favorites",
  );
  expect(title([team("BOS", 0.21), team("NYK", 0.23)]).headline).toMatch(
    /^The Knicks and Celtics are neck/,
  );
});

test("a longer petal is a higher percentile", () => {
  const skills = (percentile) =>
    ["Points per 75", "Assist %", "Blocks per 75"].map((name, i) => ({
      name,
      percentile: i ? 50 : percentile,
    }));
  const ink = (n) => dots(petals(skills(n))).reduce((s, d) => s + d.r ** 2, 0);
  expect(ink(90)).toBeGreaterThan(ink(40));
  expect(petals(skills(50).slice(1))).toEqual([]);
  expect(petals()).toEqual([]);
  // the same dots for everyone, so that they can glide
  expect(dots([]).length).toBe(dots(petals(skills(50))).length);
});
