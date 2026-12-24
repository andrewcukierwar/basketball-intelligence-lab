/**
 * The front page's headlines. Each is a sentence with its condition: it runs only on days when the
 * numbers say it, and nothing here knows more than the edition does.
 */
import { nickname } from "./clubs.js";
import { percent, signed } from "./numbers.js";

/** "Wembanyama", "Gilgeous-Alexander", "Brown Jr." */
export const surname = (name) => name.split(" ").slice(1).join(" ") || name;

const stop = (text) => text.replace(/\.\.$/, ".");
const round = (v) => Number(v.toFixed(1));
const top = (rows, f) =>
  rows.reduce((a, b) => (a == null || f(b) > f(a) ? b : a), null);
/** Whole days since 1970, so that a day always gives the same story. */
const count = (day) => Date.parse(day + "T00:00:00Z") / 86_400_000;

function best(all, regulars) {
  const [first, second] = [...regulars].sort((a, b) => b.net - a.net);
  const name = surname(first.name);
  if (second && round(first.net) === round(second.net))
    return {
      id: first.id,
      headline: `Nothing separates ${name} and ${surname(second.name)}.`,
    };
  const [expected, other] = all
    .filter((p) => p.projection != null)
    .sort((a, b) => b.projection - a.projection);
  if (
    !expected ||
    (other && round(expected.projection) === round(other.projection))
  )
    return { id: first.id, headline: `Nobody rates higher than ${name}.` };
  if (expected.id !== first.id)
    return {
      id: first.id,
      headline: `${surname(expected.name)} was projected to be the best. ${name} has been.`,
    };
  const change = round(first.net) - round(first.projection);
  if (change >= 0.5)
    return {
      id: first.id,
      headline: `${name} was projected to be the best. So far, even better.`,
    };
  return {
    id: first.id,
    headline:
      change > -0.5
        ? `${name} was projected to be the best. So far, so good.`
        : `${name} is still the best, but short of the projection.`,
  };
}

function surprise(regulars) {
  const gain = (p) => p.net - p.projection;
  const rows = regulars
    .filter((p) => p.projection != null)
    .sort((a, b) => gain(b) - gain(a));
  const [first, second] = rows;
  // The largest gain is a story when it is clear of the next one and of the usual doubt.
  if (
    !second ||
    round(gain(first)) <= round(gain(second)) ||
    gain(first) < 1.96 * first.net_sd
  )
    return null;
  return {
    id: first.id,
    headline: `Nobody has beaten a projection like ${first.name}.`,
  };
}

/**
 * The lead: a new best player if there is one this week, else the best player and the largest
 * surprise by turns. `regulars` are the players the page shows, `all` everyone with a rating.
 */
export function lead(all, regulars, day) {
  if (!regulars.length) return null;
  const now = best(all, regulars);
  const ago = (p) => p.spark?.at(-8) ?? -Infinity;
  const before = top(regulars, ago);
  const first = regulars.find((p) => p.id === now.id);
  if (
    ago(before) > ago(first) &&
    ago(first) > -Infinity &&
    round(first.net) > round(before.net)
  )
    return {
      id: first.id,
      headline: `${surname(first.name)} has passed ${surname(before.name)} for the top spot.`,
    };
  const stories = [now, surprise(regulars)].filter(Boolean);
  const { id, headline } = stories[count(day) % stories.length];
  return { id, headline: stop(headline) };
}

/** What stands under the lead: the numbers behind the headline, and how sure they are. */
export function standing(p) {
  const wide = 1.96 * p.net_sd;
  const from =
    p.projection == null
      ? "No rating to start from"
      : `Starting projection ${signed(p.projection)}`;
  return `${from}, now ${signed(p.net)} points per 100 possessions after ${p.games} games. The true value is likely between ${signed(p.net - wide)} and ${signed(p.net + wide)}.`;
}

/** The game nearest to even; one forecast before tip-off comes first if there is any. */
export function closest(games) {
  const fair = games.filter((g) => g.made === "before");
  const game = top(
    fair.length ? fair : games,
    (g) => -Math.abs(g.chance - 0.5),
  );
  if (!game) return null;
  const [home, away] = [nickname(game.home), nickname(game.away)];
  const [ahead, behind] = game.chance > 0.5 ? [home, away] : [away, home];
  const chance = Math.max(game.chance, 1 - game.chance);
  const headline =
    percent(chance) === "50%"
      ? `${away}–${home} is a coin flip`
      : chance < 0.6
        ? `${ahead} by a hair over the ${behind}`
        : `${ahead} over the ${behind} is as close as it gets`;
  return { game, headline };
}

export function riser(moves) {
  const up = moves?.up?.[0];
  if (!up || round(up.change) <= 0) return null;
  return {
    ...up,
    since: moves.since,
    headline: `${up.name} is up ${round(up.change).toFixed(1)}, more than anyone`,
  };
}

/** The lead of a finished season: its best player at the end. */
export function bestOf(regulars, season) {
  const [first, second] = [...regulars].sort((a, b) => b.net - a.net);
  if (!first) return null;
  return {
    id: first.id,
    headline:
      second && round(first.net) === round(second.net)
        ? stop(
            `Nothing separated ${surname(first.name)} and ${surname(second.name)} in ${season}.`,
          )
        : `${first.name} was the best player of ${season}.`,
  };
}

export function finish(p) {
  const wide = 1.96 * p.net_sd;
  const from =
    p.projection == null
      ? "No rating to start from"
      : `Projected at ${signed(p.projection)} on opening night`;
  return `${from}, ${signed(p.net)} points per 100 possessions at the end, after ${p.games} games. The true value was likely between ${signed(p.net - wide)} and ${signed(p.net + wide)}.`;
}

export function title(teams, most = 8) {
  const rows = teams
    .map((t) => ({ id: t.id, chance: t.reached.at(-1) }))
    .filter((t) => t.chance > 0)
    .sort((a, b) => b.chance - a.chance);
  if (!rows.length) return null;
  const [a, b] = rows;
  return {
    rows: rows.slice(0, most),
    headline:
      b && Math.round(100 * a.chance) - Math.round(100 * b.chance) <= 3
        ? `The ${nickname(a.id)} and ${nickname(b.id)} are neck and neck for the title`
        : `The ${nickname(a.id)} are title favorites`,
  };
}
