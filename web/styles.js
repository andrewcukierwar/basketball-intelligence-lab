/** The sums behind the style map: who plays alike, and how players like that aged (#892). */

const AGE_SPAN = 4; // years that count as one standard deviation, as in bil.site.profiles
export const YEARS = 5;

/** One object per player and season from the page's columns. */
export function open(data) {
  const { id, season, team, age, minutes, net, type, z } = data.rows;
  return id.map((who, i) => {
    const style = z.map((column) => column[i] / 100);
    const [x, y] = place(data, style);
    return {
      key: `${who}-${season[i]}`,
      id: who,
      name: data.names[who],
      season: season[i],
      team: team[i],
      age: age[i],
      minutes: minutes[i],
      net: net[i],
      type: data.types[type[i]],
      style,
      x,
      y,
    };
  });
}

/** Where a style falls on the map. A number left open counts as average. */
export const place = ({ axes, middle }, style) =>
  axes.map(({ weights }) =>
    weights.reduce((sum, w, i) => sum + w * ((style[i] ?? 0) - middle[i]), 0),
  );

/** The wish says nothing yet. */
export const isOpen = (wish) =>
  wish.age == null && wish.style.every((v) => v == null);

/**
 * The seasons closest to a wish `{style, age}`, one per player. Numbers left open do not count.
 * With all numbers set this is the "most similar seasons" of a profile.
 */
export function nearest(rows, wish, { count = 10, without, keep } = {}) {
  if (isOpen(wish)) return [];
  const asked = wish.style.flatMap((v, i) => (v == null ? [] : [[i, v]]));
  const found = rows
    .filter((r) => r.id !== without && (!keep || keep(r)))
    .map((r) => {
      let gap = 0;
      for (const [i, v] of asked) gap += (r.style[i] - v) ** 2;
      if (wish.age != null)
        gap += r.age == null ? 4 : ((r.age - wish.age) / AGE_SPAN) ** 2;
      return {
        ...r,
        similarity: Math.round(
          100 * Math.exp(-gap / (2 * Math.max(1, asked.length))),
        ),
        gap,
      };
    })
    .sort((a, b) => a.gap - b.gap);
  const seen = new Set();
  return found.filter((r) => !seen.has(r.id) && seen.add(r.id)).slice(0, count);
}

/** The closest seasons with a rating and at least one finished season after them. */
export const followed = (rows, wish, now, without) =>
  nearest(rows, wish, {
    without,
    keep: (r) => r.net != null && r.season < now - 1,
  }).map((r) => ({ ...r, later: later(rows, r, now) }));

/**
 * A season's rating and those of the next five years. `null` is a season under 500 minutes, and
 * `undefined` one that is not finished.
 */
export function later(rows, comp, now) {
  const by = new Map(
    rows.filter((r) => r.id === comp.id).map((r) => [r.season, r.net]),
  );
  return Array.from({ length: YEARS + 1 }, (_, n) =>
    comp.season + n >= now ? undefined : (by.get(comp.season + n) ?? null),
  );
}

/** For each year after: how many could have played, how many did, and their average change. */
export const aged = (comps) =>
  Array.from({ length: YEARS }, (_, n) => {
    const past = comps.filter((c) => c.later[n + 1] !== undefined);
    const still = past.filter((c) => c.later[n + 1] != null);
    const change = still.map((c) => c.later[n + 1] - c.later[0]);
    return {
      year: n + 1,
      possible: past.length,
      played: still.length,
      change: change.length
        ? change.reduce((a, b) => a + b, 0) / change.length
        : null,
    };
  });
