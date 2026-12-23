/** Fantasy values. Percentages count as makes above the group's average, so volume matters. */
export const CATEGORIES = [
  ["pts", "Points", "PTS"],
  ["reb", "Rebounds", "REB"],
  ["ast", "Assists", "AST"],
  ["fg3m", "Threes", "3PM"],
  ["stl", "Steals", "STL"],
  ["blk", "Blocks", "BLK"],
  ["tov", "Turnovers", "TOV"],
  ["fg", "FG%", "FG%"],
  ["ft", "FT%", "FT%"],
];
export const POINTS = {
  pts: 1,
  reb: 1.2,
  ast: 1.5,
  fg3m: 0.5,
  stl: 3,
  blk: 3,
  tov: -1,
};
const STATS = Object.keys(POINTS);
const SHOTS = ["fgm", "fga", "ftm", "fta"];
export const SPANS = {
  season: "Rest of season, total",
  game: "Rest of season, per game",
  week: "Next 7 days",
  today: "Today",
};

/** A player's expected stats over a span, or null if the player has no game in it. */
export function line(p, span) {
  if (span === "today") {
    if (!p.today) return null;
    // Today's lines have no shot attempts, so those come from the rates.
    const part = p.today.minutes / 36;
    return {
      games: 1,
      minutes: p.today.minutes,
      ...Object.fromEntries(STATS.map((k) => [k, p.today[k]])),
      ...Object.fromEntries(SHOTS.map((k) => [k, p.rates[k] * part])),
    };
  }
  const games =
    span === "game" ? 1 : p.share * (span === "week" ? p.week : p.left);
  if (!games) return null;
  return {
    games,
    minutes: p.minutes,
    ...Object.fromEntries(
      [...STATS, ...SHOTS].map((k) => [
        k,
        ((p.rates[k] * p.minutes) / 36) * games,
      ]),
    ),
  };
}

const sum = (rows, k) => rows.reduce((s, r) => s + r[k], 0);

function scored(rows, pool, weights) {
  const fg = sum(pool, "fgm") / sum(pool, "fga"),
    ft = sum(pool, "ftm") / sum(pool, "fta");
  const value = (r, k) =>
    k === "fg"
      ? r.fgm - fg * r.fga
      : k === "ft"
        ? r.ftm - ft * r.fta
        : k === "tov"
          ? -r.tov
          : r[k];
  const scale = Object.fromEntries(
    CATEGORIES.map(([k]) => {
      const v = pool.map((r) => value(r, k));
      const mean = v.reduce((a, b) => a + b, 0) / v.length;
      const sd = Math.sqrt(
        v.reduce((a, b) => a + (b - mean) ** 2, 0) / v.length,
      );
      return [k, [mean, sd || 1]];
    }),
  );
  return rows.map((r) => {
    const z = Object.fromEntries(
      CATEGORIES.map(([k]) => [k, (value(r, k) - scale[k][0]) / scale[k][1]]),
    );
    return {
      ...r,
      z,
      value: CATEGORIES.reduce((s, [k]) => s + (weights[k] ?? 1) * z[k], 0),
    };
  });
}

/** Nine-category values against the players a league would roster (`size` of them). */
export function nineCategory(rows, size, weights = {}) {
  if (!rows.length) return [];
  let made = [...rows].sort((a, b) => b.pts - a.pts);
  // The rostered group depends on the values and the values on the group, so repeat.
  for (let i = 0; i < 10; i++)
    made = scored(rows, made.slice(0, size), weights).sort(
      (a, b) => b.value - a.value,
    );
  return made;
}

export const pointsLeague = (rows, weights) =>
  rows
    .map((r) => ({
      ...r,
      value: STATS.reduce((s, k) => s + (weights[k] || 0) * r[k], 0),
    }))
    .sort((a, b) => b.value - a.value);
